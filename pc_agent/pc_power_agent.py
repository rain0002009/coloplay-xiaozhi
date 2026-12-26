#!/usr/bin/env python3
"""Windows 局域网电脑关机代理服务（零第三方依赖，仅使用 Python 标准库）。

用途：
  配合 COLO PLAY 小智 AI 插件的 MCP 工具（shutdown_pc / cancel_shutdown / get_pc_status），
  在局域网内安全接收语音关机与取消关机请求。

安全机制：
  1. 强制共享密钥鉴权（X-Auth-Token / Authorization: Bearer），使用 hmac.compare_digest 防时序攻击。
  2. 默认仅允许局域网私网与本机回环 IP 访问（RFC1918 / Loopback / Link-Local），拒绝公网来源。
  3. 严格参数校验与延迟范围限制（0..300 秒，默认 5 秒），使用 subprocess 参数数组禁止 shell 注入。
  4. 内置 --dry-run 演练模式：仅记录并模拟倒计时状态，绝不调用真实 shutdown.exe。
"""

from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import logging
import os
import platform
import secrets
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 18765
DEFAULT_DELAY_SECONDS = 5
MIN_DELAY_SECONDS = 0
MAX_DELAY_SECONDS = 300
MAX_BODY_BYTES = 8192

LOG = logging.getLogger("pc_power_agent")


def is_lan_or_loopback_ip(ip_str: str) -> bool:
    """判断客户端来源 IP 是否为本机回环或局域网私有地址。"""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(addr.is_loopback or addr.is_private or addr.is_link_local)


def clamp_delay(value: Any, default: int = DEFAULT_DELAY_SECONDS) -> tuple[Optional[int], Optional[str]]:
    """校验延迟关机秒数，必须为 [0, 300] 区间内的整数。"""
    if value is None:
        return default, None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None, "delay_seconds 必须是整数"
    if isinstance(value, float) and not value.is_integer():
        return None, "delay_seconds 必须是整数"
    delay = int(value)
    if delay < MIN_DELAY_SECONDS or delay > MAX_DELAY_SECONDS:
        return None, f"delay_seconds 必须在 {MIN_DELAY_SECONDS} 到 {MAX_DELAY_SECONDS} 之间"
    return delay, None


class PowerController:
    """封装 Windows 电源命令执行与倒计时状态（支持 dry-run 与自定义 runner）。"""

    def __init__(
        self,
        *,
        dry_run: bool = False,
        default_delay: int = DEFAULT_DELAY_SECONDS,
        allow_sleep: bool = False,
        runner: Optional[Callable[[list[str]], tuple[int, str, str]]] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.dry_run = dry_run
        self.default_delay = default_delay
        self.allow_sleep = allow_sleep
        self._runner = runner or self._default_runner
        self._clock = clock
        self._lock = threading.Lock()
        self._scheduled_deadline: Optional[float] = None
        self._last_command: Optional[list[str]] = None
        self._history: list[dict[str, Any]] = []

    @staticmethod
    def _default_runner(cmd: list[str]) -> tuple[int, str, str]:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=10,
            shell=False,
            creationflags=creationflags,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()

    def _remaining_locked(self) -> tuple[bool, int]:
        if self._scheduled_deadline is None:
            return False, 0
        rem = self._scheduled_deadline - self._clock()
        if rem <= 0:
            self._scheduled_deadline = None
            return False, 0
        return True, int(rem + 0.999)

    def status(self) -> dict[str, Any]:
        with self._lock:
            scheduled, remaining = self._remaining_locked()
            return {
                "ok": True,
                "service": "coloplay-pc-power-agent",
                "hostname": socket.gethostname(),
                "platform": platform.system(),
                "dry_run": self.dry_run,
                "shutdown_scheduled": scheduled,
                "remaining_seconds": remaining,
                "last_command": self._last_command,
            }

    def schedule_shutdown(
        self,
        *,
        delay_seconds: Any = None,
        force: bool = False,
        reason: str = "coloplay_xiaozhi_voice",
    ) -> tuple[int, dict[str, Any]]:
        delay, err = clamp_delay(delay_seconds, self.default_delay)
        if err is not None or delay is None:
            return 400, {"ok": False, "error": err or "invalid delay_seconds"}

        cmd = ["shutdown", "/s", "/t", str(delay)]
        if force:
            cmd.append("/f")
        safe_reason = "".join(ch for ch in str(reason or "") if ch.isalnum() or ch in ("_", "-", " "))[:64]
        if safe_reason:
            cmd.extend(["/c", f"ColoPlay Xiaozhi: {safe_reason}"])

        with self._lock:
            self._last_command = list(cmd)
            if self.dry_run:
                self._scheduled_deadline = self._clock() + max(delay, 1)
                self._history.append({"action": "shutdown", "cmd": list(cmd), "dry_run": True})
                LOG.info("[DRY-RUN] 模拟关机命令: %s", " ".join(cmd))
                return 200, {
                    "ok": True,
                    "dry_run": True,
                    "delay_seconds": delay,
                    "force": bool(force),
                    "command": cmd,
                    "message": f"[演练模式] 已模拟安排电脑在 {delay} 秒后关机，不会真正断电。",
                }

            if platform.system() != "Windows":
                return 501, {
                    "ok": False,
                    "error": "当前操作系统不是 Windows，请使用 --dry-run 测试",
                }

            rc, out, err_out = self._runner(cmd)
            self._history.append({"action": "shutdown", "cmd": list(cmd), "rc": rc, "dry_run": False})
            if rc != 0:
                detail = err_out or out or f"shutdown exited with code {rc}"
                LOG.error("执行关机命令失败 (rc=%s): %s", rc, detail)
                return 500, {"ok": False, "error": f"关机命令执行失败: {detail}"}

            self._scheduled_deadline = self._clock() + max(delay, 1)
            LOG.info("已安排系统在 %d 秒后关机 (force=%s)", delay, force)
            return 200, {
                "ok": True,
                "dry_run": False,
                "delay_seconds": delay,
                "force": bool(force),
                "message": f"已安排 Windows 电脑在 {delay} 秒后关机，如需反悔请说取消关机。",
            }

    def cancel_shutdown(self) -> tuple[int, dict[str, Any]]:
        cmd = ["shutdown", "/a"]
        with self._lock:
            scheduled, _ = self._remaining_locked()
            self._last_command = list(cmd)
            if self.dry_run:
                self._scheduled_deadline = None
                self._history.append({"action": "cancel", "cmd": list(cmd), "dry_run": True})
                LOG.info("[DRY-RUN] 模拟取消关机命令: %s", " ".join(cmd))
                msg = (
                    "[演练模式] 已取消模拟的关机倒计时。"
                    if scheduled
                    else "[演练模式] 当前没有进行中的关机倒计时（已执行取消指令）。"
                )
                return 200, {
                    "ok": True,
                    "dry_run": True,
                    "was_scheduled": scheduled,
                    "command": cmd,
                    "message": msg,
                }

            if platform.system() != "Windows":
                return 501, {"ok": False, "error": "当前操作系统不是 Windows"}

            rc, out, err_out = self._runner(cmd)
            self._scheduled_deadline = None
            self._history.append({"action": "cancel", "cmd": list(cmd), "rc": rc, "dry_run": False})
            # Windows: 1116 = ERROR_NO_SHUTDOWN_IN_PROGRESS
            if rc == 1116:
                return 200, {
                    "ok": True,
                    "dry_run": False,
                    "was_scheduled": False,
                    "message": "当前没有正在进行的关机计划。",
                }
            if rc != 0:
                detail = err_out or out or f"shutdown /a exited with code {rc}"
                LOG.error("取消关机失败 (rc=%s): %s", rc, detail)
                return 500, {"ok": False, "error": f"取消关机失败: {detail}"}

            LOG.info("已取消 Windows 关机计划")
            return 200, {
                "ok": True,
                "dry_run": False,
                "was_scheduled": True,
                "message": "已成功取消 Windows 电脑关机计划。",
            }


def create_server(
    *,
    host: str,
    port: int,
    token: str,
    controller: PowerController,
    lan_only: bool = True,
) -> ThreadingHTTPServer:
    """构建 HTTP 服务端实例（便于主程序和单元测试复用）。"""
    if not token or len(token) < 8:
        raise ValueError("token 不能为空且长度至少为 8 位字符")

    class PowerRequestHandler(BaseHTTPRequestHandler):
        server_version = "ColoPlayPCPowerAgent/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:
            LOG.info("%s - %s", self.client_address[0], fmt % args)

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def _check_lan(self) -> bool:
            if not lan_only:
                return True
            client_ip = self.client_address[0]
            if not is_lan_or_loopback_ip(client_ip):
                LOG.warning("拒绝非局域网来源访问: %s", client_ip)
                self._send_json(403, {"ok": False, "error": "仅允许局域网设备访问"})
                return False
            return True

        def _check_auth(self) -> bool:
            hdr = self.headers.get("X-Auth-Token", "")
            if not hdr:
                auth = self.headers.get("Authorization", "")
                if auth.lower().startswith("bearer "):
                    hdr = auth[7:].strip()
            if not hdr or not hmac.compare_digest(hdr, token):
                LOG.warning("鉴权失败: client=%s path=%s", self.client_address[0], self.path)
                self._send_json(401, {"ok": False, "error": "无效的 X-Auth-Token"})
                return False
            return True

        def _read_json_body(self) -> tuple[Optional[dict[str, Any]], Optional[str]]:
            cl_str = self.headers.get("Content-Length", "0")
            try:
                cl = int(cl_str)
            except ValueError:
                return None, "无效的 Content-Length"
            if cl < 0 or cl > MAX_BODY_BYTES:
                return None, f"请求体过大（上限 {MAX_BODY_BYTES} 字节）"
            if cl == 0:
                return {}, None
            raw = self.rfile.read(cl)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return None, "请求体不是合法 JSON"
            if not isinstance(data, dict):
                return None, "JSON 根对象必须为 dict"
            return data, None

        def do_GET(self) -> None:
            if not self._check_lan():
                return
            path = self.path.split("?", 1)[0]
            if path == "/health":
                self._send_json(200, {"ok": True, "service": "coloplay-pc-power-agent"})
                return
            if path == "/api/power/status":
                if not self._check_auth():
                    return
                self._send_json(200, controller.status())
                return
            self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            if not self._check_lan():
                return
            if not self._check_auth():
                return
            path = self.path.split("?", 1)[0]
            body, err = self._read_json_body()
            if err is not None or body is None:
                self._send_json(400, {"ok": False, "error": err or "bad request"})
                return

            if path == "/api/power/shutdown":
                status, payload = controller.schedule_shutdown(
                    delay_seconds=body.get("delay_seconds"),
                    force=bool(body.get("force", False)),
                    reason=str(body.get("reason", "coloplay_xiaozhi_voice")),
                )
                self._send_json(status, payload)
                return

            if path == "/api/power/cancel":
                status, payload = controller.cancel_shutdown()
                self._send_json(status, payload)
                return

            self._send_json(404, {"ok": False, "error": "not found"})

    return ThreadingHTTPServer((host, port), PowerRequestHandler)


def load_config(config_path: Path) -> dict[str, Any]:
    if not config_path.exists():
        return {}
    with config_path.open("r", encoding="utf-8") as fp:
        data = json.load(fp)
    if not isinstance(data, dict):
        raise ValueError(f"配置文件格式错误: {config_path}")
    return data


def detect_lan_ip() -> str:
    """尽量探测本机主局域网 IPv4 地址，仅用于启动日志提示。"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))
            return str(s.getsockname()[0])
    except OSError:
        return "127.0.0.1"


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="COLO PLAY 小智 AI Windows 局域网关机代理")
    parser.add_argument(
        "--config",
        default=str(Path(__file__).with_name("config.json")),
        help="配置文件路径（默认同目录 config.json）",
    )
    parser.add_argument("--host", default=None, help="监听地址（默认 0.0.0.0）")
    parser.add_argument("--port", type=int, default=None, help="监听端口（默认 18765）")
    parser.add_argument("--token", default=None, help="覆盖配置中的共享密钥")
    parser.add_argument("--default-delay", type=int, default=None, help="默认关机延迟秒数（默认 5）")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="安全演练模式：仅记录并模拟关机/取消关机，绝不真正关闭电脑",
    )
    parser.add_argument(
        "--generate-config",
        action="store_true",
        help="若配置文件不存在，自动生成带随机安全密钥的 config.json 后退出",
    )
    parser.add_argument("--log-file", default=None, help="日志文件路径（可选）")
    args = parser.parse_args(argv)

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if args.log_file:
        handlers.append(logging.FileHandler(args.log_file, encoding="utf-8"))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=handlers,
    )

    cfg_path = Path(args.config)
    if args.generate_config:
        if cfg_path.exists():
            LOG.info("配置文件已存在: %s", cfg_path)
            return 0
        generated = {
            "host": DEFAULT_HOST,
            "port": DEFAULT_PORT,
            "token": secrets.token_urlsafe(24),
            "default_delay_seconds": DEFAULT_DELAY_SECONDS,
            "lan_only": True,
            "dry_run": False,
        }
        cfg_path.write_text(json.dumps(generated, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        LOG.info("已生成配置文件: %s (LAN IP: %s)", cfg_path, detect_lan_ip())
        return 0

    cfg = load_config(cfg_path)
    host = args.host or str(cfg.get("host", DEFAULT_HOST))
    port = args.port or int(cfg.get("port", DEFAULT_PORT))
    token = args.token or os.environ.get("PC_POWER_TOKEN") or str(cfg.get("token", ""))
    default_delay = (
        args.default_delay
        if args.default_delay is not None
        else int(cfg.get("default_delay_seconds", DEFAULT_DELAY_SECONDS))
    )
    lan_only = bool(cfg.get("lan_only", True))
    dry_run = bool(args.dry_run or cfg.get("dry_run", False))

    if not token or token == "CHANGE_ME_TO_A_RANDOM_SECRET":
        LOG.error(
            "缺少有效安全密钥！请先运行 `python pc_power_agent.py --generate-config` "
            "或在 %s 中设置至少 8 位随机 token。",
            cfg_path,
        )
        return 2

    controller = PowerController(dry_run=dry_run, default_delay=default_delay)
    server = create_server(host=host, port=port, token=token, controller=controller, lan_only=lan_only)

    LOG.info(
        "PC Power Agent 已启动: listen=%s:%d lan_ip=%s lan_only=%s dry_run=%s default_delay=%ds",
        host,
        port,
        detect_lan_ip(),
        lan_only,
        dry_run,
        default_delay,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOG.info("收到退出信号，正在停止服务...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
