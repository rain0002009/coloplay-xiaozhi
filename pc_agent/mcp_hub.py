#!/usr/bin/env python3
"""COLO PLAY 标准 MCP Streamable HTTP Hub（零第三方依赖，仅使用 Python 3 标准库）。

核心能力：
  1. 标准 MCP Streamable HTTP 协议服务端（POST /mcp、DELETE /mcp、Mcp-Session-Id、JSON-RPC 2.0）。
     支持任意标准 MCP 客户端直连（COLO PLAY 小智插件、Claude/Cursor、Inspector 等）。
  2. 支持类似 Claude Desktop / Cursor 的 `mcpServers` 配置，动态挂载并聚合：
     - 内置可扩展本机工具集（shutdown_pc / cancel_shutdown / get_pc_status，可开关）
     - 任意标准外部 `stdio` 子进程 MCP Server（行分隔 JSON-RPC 2.0）
     - 任意标准外部 `http` Streamable HTTP MCP Server（支持 application/json 与 text/event-stream）
  3. 支持配置热重载（POST /api/mcp/reload），新增外部 MCP 服务无需重新编译 COLO PLAY ROM。
  4. 内置局域网 UDP 自动发现应答器（默认 UDP 18767，不泄露密钥），配合插件配置页一键填入地址。
  5. 安全防护：恒定时间密钥鉴权（Authorization: Bearer / X-Auth-Token）、仅局域网私网放行、
     参数数组防注入、--dry-run 安全演练模式（绝不触发真实关机）。
"""

from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import locale
import logging
import os
import platform
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Optional

from script_tools import (
    DEFAULT_TIMEOUT as SCRIPT_DEFAULT_TIMEOUT,
    STARTER_TEMPLATES,
    ScriptToolManager,
    validate_tool_name,
    validate_timeout,
)

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 18765
DEFAULT_DISCOVERY_PORT = 18767
DEFAULT_DELAY_SECONDS = 5
MIN_DELAY_SECONDS = 0
MAX_DELAY_SECONDS = 300
MAX_BODY_BYTES = 1024 * 1024
SUPPORTED_MCP_VERSIONS = ("2025-03-26", "2024-11-05")

LOG = logging.getLogger("coloplay_mcp_hub")


def is_lan_or_loopback_ip(ip_str: str) -> bool:
    """判断客户端来源 IP 是否为本机回环或局域网私有地址。"""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(addr.is_loopback or addr.is_private or addr.is_link_local)


def is_loopback_ip(ip_str: str) -> bool:
    """严格判断客户端来源 IP 是否仅为本机回环地址（127.0.0.1 / ::1）。"""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return bool(addr.is_loopback)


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


VIRTUAL_IFACE_KEYWORDS = (
    "mihomo",
    "clash",
    "wintun",
    "tun",
    "tap",
    "tailscale",
    "vethernet",
    "wsl",
    "docker",
    "hyper-v",
    "vmware",
    "virtualbox",
    "loopback",
    "zerotier",
    "wireguard",
    "hamachi",
    "nordlynx",
    "sangfor",
)

EXCLUDED_LAN_NETS = (
    ipaddress.ip_network("198.18.0.0/15"),   # mihomo / Clash Fake-IP / TUN
    ipaddress.ip_network("100.64.0.0/10"),   # Tailscale / CGNAT
    ipaddress.ip_network("169.254.0.0/16"),  # APIPA Link-Local
    ipaddress.ip_network("127.0.0.0/8"),     # Loopback
)


def is_virtual_interface_name(name: str) -> bool:
    """判断网卡名称是否属于代理 TUN / 虚拟机 / 容器等虚拟网卡。"""
    low = (name or "").lower()
    for kw in VIRTUAL_IFACE_KEYWORDS:
        if kw in low:
            return True
    return False


def is_usable_lan_ip(ip_str: str) -> bool:
    """判断 IPv4 地址是否为局域网设备真正可达的物理私网地址（排除 198.18/15、100.64/10、169.254/16、127/8）。"""
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if not isinstance(addr, ipaddress.IPv4Address):
        return False
    if addr.is_multicast or addr.is_unspecified or addr.is_loopback or addr.is_link_local:
        return False
    for net in EXCLUDED_LAN_NETS:
        if addr in net:
            return False
    return bool(addr.is_private)


def parse_windows_ipconfig(text: str) -> list[dict[str, Any]]:
    """解析 Windows `ipconfig` 输出（兼容中英文），提取网卡名、IPv4 地址与是否有默认网关。"""
    adapters: list[dict[str, Any]] = []
    cur_name: Optional[str] = None
    cur_ips: list[str] = []
    cur_gw = False

    def flush() -> None:
        if cur_name and cur_ips:
            for ip in cur_ips:
                adapters.append({"interface": cur_name, "ip": ip, "has_gateway": cur_gw})

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if not line:
            continue
        if not raw_line[0].isspace() and line.endswith(":"):
            flush()
            cur_name = line[:-1].strip()
            cur_ips = []
            cur_gw = False
            continue
        if cur_name is None:
            continue
        low = line.lower()
        if "ipv4" in low or "ip address" in low:
            m = re.search(r"(\d{1,3}(?:\.\d{1,3}){3})", line)
            if m:
                cur_ips.append(m.group(1))
        elif "default gateway" in low or "默认网关" in line:
            m = re.search(r"(\d{1,3}(?:\.\d{1,3}){3})", line)
            if m and m.group(1) != "0.0.0.0":
                cur_gw = True
    flush()
    return adapters


def select_lan_candidates(adapters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """过滤虚拟网卡与假 IP 后按真实局域网可达性排序（物理有网关 > 192.168.x.x > 10.x.x.x > 172.16-31.x.x）。"""
    # 记录已明确归属于虚拟网卡（如 WSL / Hyper-V / mihomo / VMware）的 IP，避免被 host 兜底重复带入
    virtual_ips: set[str] = set()
    for item in adapters:
        iface = str(item.get("interface") or "")
        ip = str(item.get("ip") or "").strip()
        if ip and is_virtual_interface_name(iface):
            virtual_ips.add(ip)

    seen: set[str] = set()
    candidates: list[dict[str, Any]] = []
    for item in adapters:
        iface = str(item.get("interface") or "")
        ip = str(item.get("ip") or "").strip()
        has_gw = bool(item.get("has_gateway", False))
        if not ip or ip in seen or ip in virtual_ips:
            continue
        if not is_usable_lan_ip(ip):
            continue
        if is_virtual_interface_name(iface):
            continue
        seen.add(ip)
        candidates.append({"interface": iface or "LAN", "ip": ip, "has_gateway": has_gw})

    def _rank(entry: dict[str, Any]) -> tuple[int, int, int, str]:
        ip = entry["ip"]
        iface_low = entry["interface"].lower()
        gw_score = 0 if entry["has_gateway"] else 1
        if ip.startswith("192.168."):
            subnet_score = 0
        elif ip.startswith("10."):
            subnet_score = 1
        else:
            subnet_score = 2
        # 优先有线以太网 / Wi-Fi 物理网卡
        media_score = 0 if any(k in iface_low for k in ("ethernet", "以太网")) else (
            1 if any(k in iface_low for k in ("wi-fi", "wifi", "wlan", "无线")) else 2
        )
        return (gw_score, subnet_score, media_score, ip)

    candidates.sort(key=_rank)
    return candidates


def list_lan_ips() -> list[dict[str, Any]]:
    """枚举本机所有真实可用的物理局域网 IPv4 地址（排除 mihomo/Clash 198.18.x.x、WSL/Hyper-V/Tailscale 等）。"""
    adapters: list[dict[str, Any]] = []

    if platform.system() == "Windows":
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                ["ipconfig"],
                capture_output=True,
                timeout=3,
                shell=False,
                creationflags=creationflags,
            )
            if proc.returncode == 0 and proc.stdout:
                raw_bytes = proc.stdout
                text = ""
                try:
                    import ctypes

                    oem_cp = f"cp{ctypes.windll.kernel32.GetOEMCP()}"
                    text = raw_bytes.decode(oem_cp, errors="replace")
                except Exception:
                    enc = locale.getpreferredencoding(False) or "mbcs"
                    text = raw_bytes.decode(enc, errors="replace")
                adapters.extend(parse_windows_ipconfig(text))
        except Exception:
            pass

    # 补充标准库本机地址枚举（跨平台兜底，按同样规则过滤 198.18/15 等无效地址）
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = str(info[4][0])
            adapters.append({"interface": "host", "ip": ip, "has_gateway": False})
    except OSError:
        pass

    return select_lan_candidates(adapters)


def detect_lan_ip(*, peer_ip: Optional[str] = None) -> str:
    """探测本机真实局域网 IPv4 地址；若传入局域网 peer_ip，优先使用系统路由表直达该设备的本机网卡 IP。"""
    if peer_ip and is_usable_lan_ip(peer_ip):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((peer_ip, 9))
                local_ip = str(s.getsockname()[0])
                if is_usable_lan_ip(local_ip):
                    return local_ip
        except OSError:
            pass

    cands = list_lan_ips()
    if cands:
        return str(cands[0]["ip"])

    # 兜底：UDP 路由探测（依然严格过滤 198.18.0.0/15 等代理虚拟网卡 IP）
    for target in ("192.168.1.1", "192.168.0.1", "10.0.0.1"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((target, 80))
                ip = str(s.getsockname()[0])
                if is_usable_lan_ip(ip):
                    return ip
        except OSError:
            pass

    return "127.0.0.1"


def parse_sse_json_rpc(raw_text: str) -> Optional[dict[str, Any]]:
    """从 Streamable HTTP text/event-stream (SSE) 响应体中提取最后一条 JSON-RPC 响应。"""
    last_obj: Optional[dict[str, Any]] = None
    data_lines: list[str] = []

    def flush() -> None:
        nonlocal last_obj
        if not data_lines:
            return
        payload = "\n".join(data_lines).strip()
        data_lines.clear()
        if not payload or payload == "[DONE]":
            return
        try:
            parsed = json.loads(payload)
            if isinstance(parsed, dict) and ("result" in parsed or "error" in parsed):
                last_obj = parsed
        except json.JSONDecodeError:
            pass

    for line in raw_text.splitlines():
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
        elif line.strip() == "":
            flush()
    flush()
    return last_obj


class PowerController:
    """内置 Windows 电源控制器（支持 dry-run 与自定义 runner）。"""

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
                "service": "coloplay-mcp-hub",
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
        reason: str = "coloplay_xiaozhi_mcp",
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
                return 501, {"ok": False, "error": "当前操作系统不是 Windows，请使用 --dry-run 测试"}

            rc, out, err_out = self._runner(cmd)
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


class BaseUpstreamMcpClient:
    """外部标准 MCP 服务端适配器基类。"""

    def __init__(self, name: str, tool_prefix: str = "", timeout: float = 15.0) -> None:
        self.name = name
        self.tool_prefix = tool_prefix
        self.timeout = timeout
        self.last_error: Optional[str] = None

    def list_tools(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def close(self) -> None:
        pass


class StdioMcpUpstream(BaseUpstreamMcpClient):
    """标准 MCP stdio 子进程客户端（每行一条 JSON-RPC 2.0 消息）。"""

    def __init__(
        self,
        name: str,
        *,
        command: str,
        args: Optional[list[str]] = None,
        env: Optional[dict[str, str]] = None,
        cwd: Optional[str] = None,
        tool_prefix: str = "",
        timeout: float = 15.0,
    ) -> None:
        super().__init__(name, tool_prefix=tool_prefix, timeout=timeout)
        self.command = command
        self.args = list(args or [])
        self.env = dict(env or {})
        self.cwd = cwd
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[str]] = None
        self._initialized = False
        self._next_id = 0

    def _ensure_started_locked(self) -> None:
        if self._proc is not None and self._proc.poll() is None and self._initialized:
            return
        self._close_locked()
        merged_env = os.environ.copy()
        merged_env.update({str(k): str(v) for k, v in self.env.items()})
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            [self.command, *self.args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=merged_env,
            cwd=self.cwd or None,
            shell=False,
            creationflags=creationflags,
        )
        init_resp = self._rpc_locked(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "coloplay-mcp-hub", "version": "2.0.0"},
            },
        )
        if "error" in init_resp:
            raise RuntimeError(f"stdio initialize error: {init_resp['error']}")
        self._notify_locked("notifications/initialized", {})
        self._initialized = True

    def _notify_locked(self, method: str, params: dict[str, Any]) -> None:
        assert self._proc is not None and self._proc.stdin is not None
        line = json.dumps({"jsonrpc": "2.0", "method": method, "params": params}, ensure_ascii=False)
        self._proc.stdin.write(line + "\n")
        self._proc.stdin.flush()

    def _readline_with_timeout(self, timeout: float) -> Optional[str]:
        assert self._proc is not None and self._proc.stdout is not None
        result: list[Optional[str]] = [None]
        err: list[Optional[BaseException]] = [None]

        def reader() -> None:
            try:
                assert self._proc is not None and self._proc.stdout is not None
                result[0] = self._proc.stdout.readline()
            except BaseException as exc:  # pragma: no cover
                err[0] = exc

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        t.join(timeout)
        if t.is_alive():
            raise TimeoutError(f"stdio MCP '{self.name}' timed out after {timeout}s")
        if err[0] is not None:
            raise err[0]
        return result[0]

    def _rpc_locked(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        assert self._proc is not None and self._proc.stdin is not None
        self._next_id += 1
        req_id = self._next_id
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
        self._proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self._proc.stdin.flush()

        deadline = time.monotonic() + self.timeout
        while True:
            rem = deadline - time.monotonic()
            if rem <= 0:
                raise TimeoutError(f"stdio MCP '{self.name}' response timeout")
            line = self._readline_with_timeout(rem)
            if not line:
                raise RuntimeError(f"stdio MCP '{self.name}' exited unexpectedly (rc={self._proc.poll()})")
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(msg, dict) and msg.get("id") == req_id:
                return msg

    def _close_locked(self) -> None:
        self._initialized = False
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except OSError:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        for stream in (proc.stdout, proc.stderr):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass

    def list_tools(self) -> list[dict[str, Any]]:
        with self._lock:
            try:
                self._ensure_started_locked()
                tools: list[dict[str, Any]] = []
                cursor: Optional[str] = None
                for _ in range(10):
                    params: dict[str, Any] = {}
                    if cursor:
                        params["cursor"] = cursor
                    resp = self._rpc_locked("tools/list", params)
                    if "error" in resp:
                        raise RuntimeError(str(resp["error"]))
                    res = resp.get("result") or {}
                    batch = res.get("tools") or []
                    if isinstance(batch, list):
                        tools.extend(t for t in batch if isinstance(t, dict) and t.get("name"))
                    cursor = res.get("nextCursor")
                    if not cursor:
                        break
                self.last_error = None
                return tools
            except Exception as exc:
                self.last_error = str(exc)
                self._close_locked()
                raise

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            try:
                self._ensure_started_locked()
                resp = self._rpc_locked("tools/call", {"name": tool_name, "arguments": arguments})
                if "error" in resp:
                    msg = resp["error"].get("message") if isinstance(resp["error"], dict) else str(resp["error"])
                    return {"content": [{"type": "text", "text": f"MCP error: {msg}"}], "isError": True}
                res = resp.get("result")
                self.last_error = None
                if isinstance(res, dict) and isinstance(res.get("content"), list):
                    return res
                return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}], "isError": False}
            except Exception as exc:
                self.last_error = str(exc)
                self._close_locked()
                return {"content": [{"type": "text", "text": f"上游 stdio MCP '{self.name}' 调用失败: {exc}"}], "isError": True}

    def close(self) -> None:
        with self._lock:
            self._close_locked()


class HttpMcpUpstream(BaseUpstreamMcpClient):
    """标准上游 MCP Streamable HTTP 客户端（支持 JSON 与 SSE 响应）。"""

    def __init__(
        self,
        name: str,
        *,
        url: str,
        headers: Optional[dict[str, str]] = None,
        tool_prefix: str = "",
        timeout: float = 15.0,
    ) -> None:
        super().__init__(name, tool_prefix=tool_prefix, timeout=timeout)
        self.url = url
        self.headers = dict(headers or {})
        self._lock = threading.Lock()
        self._session_id: Optional[str] = None
        self._initialized = False
        self._next_id = 0

    def _post_raw(self, payload: dict[str, Any]) -> tuple[int, dict[str, str], Optional[dict[str, Any]]]:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        req_headers.update(self.headers)
        if self._session_id:
            req_headers["Mcp-Session-Id"] = self._session_id

        req = urllib.request.Request(self.url, data=raw, headers=req_headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                status = resp.status
                hdrs = {k.lower(): v for k, v in resp.headers.items()}
                body_text = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            status = exc.code
            hdrs = {k.lower(): v for k, v in exc.headers.items()}
            body_text = exc.read().decode("utf-8", errors="replace")

        sid = hdrs.get("mcp-session-id")
        if sid:
            self._session_id = sid

        if status == 202 or not body_text.strip():
            return status, hdrs, None

        ct = hdrs.get("content-type", "").lower()
        if "text/event-stream" in ct:
            return status, hdrs, parse_sse_json_rpc(body_text)
        try:
            parsed = json.loads(body_text)
            return status, hdrs, parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return status, hdrs, {"error": {"code": -32000, "message": body_text[:200]}}

    def _ensure_initialized_locked(self) -> None:
        if self._initialized:
            return
        self._next_id += 1
        status, _, resp = self._post_raw(
            {
                "jsonrpc": "2.0",
                "id": self._next_id,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "coloplay-mcp-hub", "version": "2.0.0"},
                },
            }
        )
        if status >= 400 or not resp or "error" in resp:
            raise RuntimeError(f"HTTP MCP '{self.name}' initialize failed (HTTP {status}): {resp}")
        self._post_raw({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
        self._initialized = True

    def _rpc_locked(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        for attempt in range(2):
            self._ensure_initialized_locked()
            self._next_id += 1
            status, _, resp = self._post_raw(
                {"jsonrpc": "2.0", "id": self._next_id, "method": method, "params": params}
            )
            if status in (400, 404) and attempt == 0 and self._session_id:
                self._session_id = None
                self._initialized = False
                continue
            if status >= 400:
                raise RuntimeError(f"HTTP {status}: {resp}")
            if not resp:
                raise RuntimeError("empty JSON-RPC response")
            return resp
        raise RuntimeError("upstream retry exhausted")

    def list_tools(self) -> list[dict[str, Any]]:
        with self._lock:
            try:
                tools: list[dict[str, Any]] = []
                cursor: Optional[str] = None
                for _ in range(10):
                    params: dict[str, Any] = {}
                    if cursor:
                        params["cursor"] = cursor
                    resp = self._rpc_locked("tools/list", params)
                    if "error" in resp:
                        raise RuntimeError(str(resp["error"]))
                    res = resp.get("result") or {}
                    batch = res.get("tools") or []
                    if isinstance(batch, list):
                        tools.extend(t for t in batch if isinstance(t, dict) and t.get("name"))
                    cursor = res.get("nextCursor")
                    if not cursor:
                        break
                self.last_error = None
                return tools
            except Exception as exc:
                self.last_error = str(exc)
                raise

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            try:
                resp = self._rpc_locked("tools/call", {"name": tool_name, "arguments": arguments})
                if "error" in resp:
                    msg = resp["error"].get("message") if isinstance(resp["error"], dict) else str(resp["error"])
                    return {"content": [{"type": "text", "text": f"MCP error: {msg}"}], "isError": True}
                res = resp.get("result")
                self.last_error = None
                if isinstance(res, dict) and isinstance(res.get("content"), list):
                    return res
                return {"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}], "isError": False}
            except Exception as exc:
                self.last_error = str(exc)
                return {"content": [{"type": "text", "text": f"上游 HTTP MCP '{self.name}' 调用失败: {exc}"}], "isError": True}


class McpAggregator:
    """聚合 `pc_agent/custom_tools/` 自定义/默认脚本工具与 `mcpServers` 外部标准 MCP 服务。"""

    def __init__(
        self,
        *,
        power_controller: PowerController,
        builtin_power_enabled: bool = False,
        mcp_servers: Optional[dict[str, dict[str, Any]]] = None,
        script_manager: Optional[ScriptToolManager] = None,
    ) -> None:
        self.power_controller = power_controller
        # 保留该属性以兼容旧配置调用；关机等工具已迁移为 custom_tools/ 下的可编辑默认脚本
        self.builtin_power_enabled = bool(builtin_power_enabled)
        self.script_manager = (
            script_manager
            if script_manager is not None
            else ScriptToolManager(
                dry_run=power_controller.dry_run,
                default_delay=power_controller.default_delay,
            )
        )
        self._lock = threading.RLock()
        self._upstreams: dict[str, BaseUpstreamMcpClient] = {}
        self._tool_routes: dict[str, tuple[str, str]] = {}  # exposed_name -> (server_name, original_name)
        self._cached_tools: list[dict[str, Any]] = []
        self._external_tools: list[dict[str, Any]] = []
        self.configure_servers(mcp_servers or {})

    def configure_servers(self, mcp_servers: dict[str, dict[str, Any]]) -> None:
        with self._lock:
            for upstream in self._upstreams.values():
                upstream.close()
            self._upstreams.clear()
            self._tool_routes.clear()
            self._cached_tools.clear()

            for name, spec in (mcp_servers or {}).items():
                if not isinstance(spec, dict):
                    continue
                if spec.get("enabled", True) is False:
                    continue
                transport = str(spec.get("transport", "")).lower()
                if not transport:
                    if spec.get("command"):
                        transport = "stdio"
                    elif spec.get("url"):
                        transport = "http"
                prefix = str(spec.get("tool_prefix", ""))
                timeout = float(spec.get("timeout", 15.0))
                if transport == "stdio" and spec.get("command"):
                    self._upstreams[name] = StdioMcpUpstream(
                        name,
                        command=str(spec["command"]),
                        args=[str(a) for a in spec.get("args", [])],
                        env=spec.get("env") if isinstance(spec.get("env"), dict) else None,
                        cwd=str(spec["cwd"]) if spec.get("cwd") else None,
                        tool_prefix=prefix,
                        timeout=timeout,
                    )
                elif transport in ("http", "streamable_http", "streamable-http") and spec.get("url"):
                    self._upstreams[name] = HttpMcpUpstream(
                        name,
                        url=str(spec["url"]),
                        headers=spec.get("headers") if isinstance(spec.get("headers"), dict) else None,
                        tool_prefix=prefix,
                        timeout=timeout,
                    )
                else:
                    LOG.warning("忽略无效的 mcpServers 条目 '%s': %s", name, spec)

    def reserved_tool_names(self) -> set[str]:
        """返回已被外部 mcpServers 占用的工具名集合（自定义/默认脚本可自由编辑与删除，但不可覆盖外部服务）。"""
        with self._lock:
            if self._upstreams and not self._tool_routes:
                self.refresh_tools()
            names: set[str] = set()
            for exposed_name, (srv_name, _) in self._tool_routes.items():
                if srv_name != "__script__":
                    names.add(exposed_name)
            return names

    def refresh_tools(self) -> list[dict[str, Any]]:
        with self._lock:
            aggregated: list[dict[str, Any]] = []
            external_list: list[dict[str, Any]] = []
            routes: dict[str, tuple[str, str]] = {}

            for srv_name, upstream in self._upstreams.items():
                try:
                    remote_tools = upstream.list_tools()
                except Exception as exc:
                    LOG.warning("拉取外部 MCP '%s' 工具列表失败: %s", srv_name, exc)
                    continue
                for raw_tool in remote_tools:
                    orig_name = str(raw_tool["name"])
                    exposed_name = f"{upstream.tool_prefix}{orig_name}" if upstream.tool_prefix else orig_name
                    if exposed_name in routes:
                        exposed_name = f"{srv_name}__{orig_name}"
                    tool_copy = dict(raw_tool)
                    tool_copy["name"] = exposed_name
                    if "inputSchema" not in tool_copy or not isinstance(tool_copy["inputSchema"], dict):
                        tool_copy["inputSchema"] = {"type": "object", "properties": {}}
                    aggregated.append(tool_copy)
                    ext_entry = dict(tool_copy)
                    ext_entry["server"] = srv_name
                    external_list.append(ext_entry)
                    routes[exposed_name] = (srv_name, orig_name)

            if self.script_manager is not None:
                for st in self.script_manager.get_mcp_tool_schemas():
                    sname = str(st["name"])
                    if sname in routes:
                        LOG.warning("脚本工具 '%s' 与外部 MCP 工具重名，已跳过注册", sname)
                        continue
                    aggregated.append(st)
                    routes[sname] = ("__script__", sname)

            self._tool_routes = routes
            self._cached_tools = aggregated
            self._external_tools = external_list
            return list(aggregated)

    def categorized_tools(self) -> dict[str, list[dict[str, Any]]]:
        with self._lock:
            self.refresh_tools()
            custom_tools = self.script_manager.list_tools(include_code=True) if self.script_manager else []
            return {
                "custom": custom_tools,
                "external": list(self._external_tools),
            }

    def get_tools(self, *, force_refresh: bool = True) -> list[dict[str, Any]]:
        if force_refresh or not self._cached_tools:
            return self.refresh_tools()
        with self._lock:
            return list(self._cached_tools)

    def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> tuple[bool, dict[str, Any]]:
        with self._lock:
            if tool_name not in self._tool_routes:
                self.refresh_tools()
            route = self._tool_routes.get(tool_name)
            if route is None:
                return False, {"code": -32602, "message": f"Unknown tool: {tool_name}"}
            srv_name, orig_name = route
            if srv_name == "__script__":
                script_mgr = self.script_manager
                if script_mgr is None:
                    return False, {"code": -32602, "message": "Script tool manager unavailable"}
                return True, script_mgr.call_tool_mcp(orig_name, arguments)
            upstream = self._upstreams.get(srv_name)
        if upstream is None:
            return False, {"code": -32602, "message": f"MCP server unavailable: {srv_name}"}
        return True, upstream.call_tool(orig_name, arguments)

    def servers_summary(self) -> list[dict[str, Any]]:
        with self._lock:
            items: list[dict[str, Any]] = []
            if self.script_manager is not None:
                enabled_scripts = [t["name"] for t in self.script_manager.list_tools(include_code=False, enabled_only=True)]
                items.append(
                    {
                        "name": "custom_scripts",
                        "transport": "script",
                        "status": "ok",
                        "tools": enabled_scripts,
                    }
                )
            for name, upstream in self._upstreams.items():
                tools = [exp for exp, (s, _) in self._tool_routes.items() if s == name]
                items.append(
                    {
                        "name": name,
                        "transport": "stdio" if isinstance(upstream, StdioMcpUpstream) else "http",
                        "status": "error" if upstream.last_error else "ok",
                        "last_error": upstream.last_error,
                        "tools": tools,
                    }
                )
            return items

    def close(self) -> None:
        with self._lock:
            for upstream in self._upstreams.values():
                upstream.close()
            self._upstreams.clear()


class LanDiscoveryResponder:
    """局域网 UDP 发现应答器（帮助 COLO PLAY 自动发现本机 MCP Hub 地址，不泄露密钥）。"""

    def __init__(
        self,
        *,
        udp_port: int,
        http_port: int,
        aggregator: McpAggregator,
        lan_only: bool = True,
        advertise_host: Optional[str] = None,
    ) -> None:
        self.udp_port = udp_port
        self.http_port = http_port
        self.aggregator = aggregator
        self.lan_only = lan_only
        self.advertise_host = advertise_host
        self._stop = threading.Event()
        self._sock: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> int:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("0.0.0.0", self.udp_port))
        sock.settimeout(0.5)
        self._sock = sock
        bound_port = int(sock.getsockname()[1])
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return bound_port

    def _loop(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set():
            try:
                data, addr = self._sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                break
            client_ip = addr[0]
            if self.lan_only and not is_lan_or_loopback_ip(client_ip):
                continue
            text = data.decode("utf-8", errors="ignore").strip()
            is_probe = text == "COLOPLAY_MCP_DISCOVER"
            if not is_probe:
                try:
                    obj = json.loads(text)
                    is_probe = isinstance(obj, dict) and obj.get("type") == "coloplay_mcp_discover"
                except json.JSONDecodeError:
                    is_probe = False
            if not is_probe:
                continue
            host = self.advertise_host or detect_lan_ip(peer_ip=client_ip)
            tools = self.aggregator.get_tools(force_refresh=False)
            reply = json.dumps(
                {
                    "type": "coloplay_mcp_announce",
                    "name": socket.gethostname(),
                    "host": host,
                    "port": self.http_port,
                    "mcp_url": f"http://{host}:{self.http_port}/mcp",
                    "tools_count": len(tools),
                },
                ensure_ascii=False,
            ).encode("utf-8")
            try:
                self._sock.sendto(reply, addr)
            except OSError:
                pass

    def stop(self) -> None:
        self._stop.set()
        if self._sock:
            try:
                self._sock.close()
            except OSError:
                pass
        if self._thread:
            self._thread.join(timeout=2)


def create_hub_server(
    *,
    host: str,
    port: int,
    token: str,
    controller: PowerController,
    aggregator: Optional[McpAggregator] = None,
    lan_only: bool = True,
    reload_callback: Optional[Callable[[], list[dict[str, Any]]]] = None,
    studio_dir: Optional[Path] = None,
) -> ThreadingHTTPServer:
    """构建标准 MCP Streamable HTTP 服务端 + 本机可视化脚本工作台（严格回环+Token 鉴权）。"""
    if not token or len(token) < 8:
        raise ValueError("token 不能为空且长度至少为 8 位字符")

    hub = aggregator or McpAggregator(power_controller=controller, builtin_power_enabled=True)
    studio_root = (studio_dir or (Path(__file__).resolve().parent / "studio")).resolve()
    sessions: dict[str, float] = {}
    sessions_lock = threading.Lock()

    class McpHubHandler(BaseHTTPRequestHandler):
        server_version = "ColoPlayMcpHub/2.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            LOG.info("%s - %s", self.client_address[0], fmt % args)

        def _send_json(
            self,
            status: int,
            payload: dict[str, Any],
            extra_headers: Optional[dict[str, str]] = None,
        ) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        _MIME_MAP = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".mjs": "application/javascript; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".ttf": "font/ttf",
            ".woff": "font/woff",
            ".woff2": "font/woff2",
            ".svg": "image/svg+xml",
            ".wasm": "application/wasm",
            ".txt": "text/plain; charset=utf-8",
        }

        def _send_static(self, relpath: str, content_type: Optional[str] = None) -> None:
            clean = urllib.parse.unquote(relpath).lstrip("/")
            if not clean or ".." in clean or "\\" in clean:
                self._send_json(400, {"ok": False, "error": "invalid asset path"})
                return
            try:
                file_path = (studio_root / clean).resolve()
                inside = file_path.is_relative_to(studio_root)
            except Exception:
                inside = False
                file_path = studio_root
            if not inside or not file_path.is_file():
                self._send_json(404, {"ok": False, "error": "studio asset not found"})
                return
            ctype = content_type or self._MIME_MAP.get(file_path.suffix.lower(), "application/octet-stream")
            raw = file_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            # 本地 vendor/monaco 资源可强缓存，主页面/业务脚本禁用缓存便于热更新
            cache_ctrl = "public, max-age=86400" if clean.startswith("vendor/") else "no-store"
            self.send_header("Cache-Control", cache_ctrl)
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def _send_empty(self, status: int, extra_headers: Optional[dict[str, str]] = None) -> None:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.end_headers()

        def _check_lan(self) -> bool:
            if not lan_only:
                return True
            client_ip = self.client_address[0]
            if not is_lan_or_loopback_ip(client_ip):
                LOG.warning("拒绝非局域网来源访问: %s", client_ip)
                self._send_json(403, {"ok": False, "error": "仅允许局域网设备访问"})
                return False
            return True

        def _check_loopback(self) -> bool:
            client_ip = self.client_address[0]
            if not is_loopback_ip(client_ip):
                LOG.warning("拒绝非本机来源访问脚本工作台: client=%s path=%s", client_ip, self.path)
                self._send_json(403, {"ok": False, "error": "脚本工作台管理接口仅允许本机 (127.0.0.1 / ::1) 访问"})
                return False
            return True

        def _extract_studio_tool_name(self, raw_segment: str) -> tuple[Optional[str], Optional[str]]:
            if ".." in raw_segment or "%2e" in raw_segment.lower() or "%2f" in raw_segment.lower() or "%5c" in raw_segment.lower():
                return None, "工具名包含非法路径字符"
            name = urllib.parse.unquote(raw_segment)
            ok, err = validate_tool_name(name)
            if not ok:
                return None, err or "非法工具名"
            return name, None

        def _check_auth(self) -> bool:
            hdr = self.headers.get("X-Auth-Token", "")
            if not hdr:
                auth = self.headers.get("Authorization", "")
                if auth.lower().startswith("bearer "):
                    hdr = auth[7:].strip()
            if not hdr or not hmac.compare_digest(hdr, token):
                LOG.warning("鉴权失败: client=%s path=%s", self.client_address[0], self.path)
                self._send_json(401, {"ok": False, "error": "无效的认证密钥"})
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
                return None, "JSON 根对象必须为 object"
            return data, None

        def _handle_mcp_post(self, body: dict[str, Any]) -> None:
            if body.get("jsonrpc") != "2.0" or not isinstance(body.get("method"), str):
                self._send_json(
                    400,
                    {"jsonrpc": "2.0", "id": body.get("id"), "error": {"code": -32600, "message": "Invalid JSON-RPC Request"}},
                )
                return

            method = body["method"]
            req_id = body.get("id")
            params = body.get("params") if isinstance(body.get("params"), dict) else {}
            in_sid = self.headers.get("Mcp-Session-Id")

            # 通知类消息（无 id）按 MCP Streamable HTTP 规范返回 202 Accepted
            if req_id is None or method.startswith("notifications/"):
                LOG.info("MCP %s -> %s (202)", self.client_address[0], method)
                self._send_empty(202, {"Mcp-Session-Id": in_sid} if in_sid else None)
                return

            if method == "initialize":
                req_ver = str(params.get("protocolVersion", SUPPORTED_MCP_VERSIONS[0]))
                chosen_ver = req_ver if req_ver in SUPPORTED_MCP_VERSIONS else SUPPORTED_MCP_VERSIONS[0]
                sid = uuid.uuid4().hex
                with sessions_lock:
                    sessions[sid] = time.monotonic()
                LOG.info("MCP %s -> initialize (ver=%s, sid=%s)", self.client_address[0], chosen_ver, sid[:8])
                self._send_json(
                    200,
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "protocolVersion": chosen_ver,
                            "capabilities": {"tools": {"listChanged": True}},
                            "serverInfo": {"name": "coloplay-mcp-hub", "version": "2.0.0"},
                        },
                    },
                    extra_headers={"Mcp-Session-Id": sid},
                )
                return

            # 若客户端携带了 Mcp-Session-Id，验证会话有效（同时允许无状态直接调用）
            extra_hdrs: dict[str, str] = {}
            if in_sid:
                with sessions_lock:
                    if in_sid not in sessions:
                        self._send_json(
                            404,
                            {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32001, "message": "Session not found"}},
                        )
                        return
                    sessions[in_sid] = time.monotonic()
                extra_hdrs["Mcp-Session-Id"] = in_sid

            if method == "ping":
                self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "result": {}}, extra_headers=extra_hdrs)
                return

            if method == "tools/list":
                all_tools = hub.get_tools(force_refresh=True)
                cursor_raw = params.get("cursor")
                offset = 0
                if cursor_raw not in (None, ""):
                    try:
                        offset = int(cursor_raw)
                        if offset < 0 or offset > len(all_tools):
                            raise ValueError
                    except (TypeError, ValueError):
                        self._send_json(
                            200,
                            {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Invalid cursor"}},
                            extra_headers=extra_hdrs,
                        )
                        return
                page_size = int(params.get("pageSize", 32))
                page_size = max(1, min(64, page_size))
                page = all_tools[offset : offset + page_size]
                res: dict[str, Any] = {"tools": page}
                if offset + page_size < len(all_tools):
                    res["nextCursor"] = str(offset + page_size)
                tool_names = [str(t.get("name", "")) for t in page]
                LOG.info("MCP %s -> tools/list (%d tools: %s)", self.client_address[0], len(tool_names), ", ".join(tool_names))
                self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "result": res}, extra_headers=extra_hdrs)
                return

            if method == "tools/call":
                tname = params.get("name")
                targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                if not isinstance(tname, str) or not tname:
                    self._send_json(
                        200,
                        {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": "Missing tool name"}},
                        extra_headers=extra_hdrs,
                    )
                    return
                found, payload = hub.call_tool(tname, targs)
                if not found:
                    LOG.info("MCP %s -> tools/call %s -> not found", self.client_address[0], tname)
                    self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "error": payload}, extra_headers=extra_hdrs)
                else:
                    is_err = bool(isinstance(payload, dict) and payload.get("isError"))
                    LOG.info("MCP %s -> tools/call %s -> isError=%s", self.client_address[0], tname, is_err)
                    self._send_json(200, {"jsonrpc": "2.0", "id": req_id, "result": payload}, extra_headers=extra_hdrs)
                return

            self._send_json(
                200,
                {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}},
                extra_headers=extra_hdrs,
            )

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            path = parsed.path

            # 可视化脚本工作台静态页面及离线 Monaco Editor 资源（仅允许本机回环访问，不泄露密钥）
            if path in ("/", "/studio", "/studio/", "/tutorial"):
                if not self._check_loopback():
                    return
                self._send_static("index.html", "text/html; charset=utf-8")
                return
            if path.startswith("/studio/"):
                if not self._check_loopback():
                    return
                self._send_static(path[len("/studio/") :])
                return

            # 脚本工作台管理 API（严格限制本机回环 + 密钥鉴权）
            if path.startswith("/api/studio/"):
                if not self._check_loopback() or not self._check_auth():
                    return
                mgr = hub.script_manager
                if mgr is None:
                    self._send_json(503, {"ok": False, "error": "脚本工具引擎未启用"})
                    return
                if path == "/api/studio/overview":
                    qs = urllib.parse.parse_qs(parsed.query)
                    runtimes = mgr.refresh_runtimes() if qs.get("refresh") == ["1"] else mgr.get_runtimes()
                    cats = hub.categorized_tools()
                    lan_ip = detect_lan_ip()
                    actual_port = int(self.server.server_address[1])
                    lan_ips = [
                        {
                            "interface": item["interface"],
                            "ip": item["ip"],
                            "has_gateway": item["has_gateway"],
                            "mcp_url": f"http://{item['ip']}:{actual_port}/mcp",
                        }
                        for item in list_lan_ips()
                    ]
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "hub_info": {
                                "lan_ip": lan_ip,
                                "lan_ips": lan_ips,
                                "port": actual_port,
                                "mcp_url": f"http://{lan_ip}:{actual_port}/mcp",
                                "dry_run": controller.dry_run,
                                "lan_only": lan_only,
                            },
                            "runtimes": runtimes,
                            "templates": STARTER_TEMPLATES,
                            "tools": cats,
                            "servers": hub.servers_summary(),
                        },
                    )
                    return
                if path == "/api/studio/runtimes":
                    qs = urllib.parse.parse_qs(parsed.query)
                    runtimes = mgr.refresh_runtimes() if qs.get("refresh") == ["1"] else mgr.get_runtimes()
                    self._send_json(200, {"ok": True, "runtimes": runtimes})
                    return
                if path == "/api/studio/tools":
                    self._send_json(200, {"ok": True, "tools": mgr.list_tools(include_code=True)})
                    return
                if path.startswith("/api/studio/tools/"):
                    raw_name = path[len("/api/studio/tools/") :]
                    if "/" in raw_name:
                        self._send_json(400, {"ok": False, "error": "非法工具名路径"})
                        return
                    tname, nerr = self._extract_studio_tool_name(raw_name)
                    if nerr or not tname:
                        self._send_json(400, {"ok": False, "error": nerr or "非法工具名"})
                        return
                    tool = mgr.get_tool(tname)
                    if not tool:
                        self._send_json(404, {"ok": False, "error": f"工具不存在: {tname}"})
                        return
                    self._send_json(200, {"ok": True, "tool": tool})
                    return
                self._send_json(404, {"ok": False, "error": "not found"})
                return

            if not self._check_lan():
                return
            if path == "/health":
                self._send_json(200, {"ok": True, "service": "coloplay-mcp-hub", "mcp_endpoint": "/mcp"})
                return
            if path == "/mcp":
                self._send_json(405, {"ok": False, "error": "Use POST /mcp for JSON-RPC Streamable HTTP"})
                return
            if path == "/api/power/status":
                if not self._check_auth():
                    return
                self._send_json(200, controller.status())
                return
            if path == "/api/mcp/servers":
                if not self._check_auth():
                    return
                hub.get_tools(force_refresh=True)
                self._send_json(200, {"ok": True, "servers": hub.servers_summary()})
                return
            self._send_json(404, {"ok": False, "error": "not found"})

        def do_PUT(self) -> None:
            path = urllib.parse.urlsplit(self.path).path
            if path.startswith("/api/studio/tools/"):
                if not self._check_loopback() or not self._check_auth():
                    return
                mgr = hub.script_manager
                if mgr is None:
                    self._send_json(503, {"ok": False, "error": "脚本工具引擎未启用"})
                    return
                raw_name = path[len("/api/studio/tools/") :]
                if "/" in raw_name:
                    self._send_json(400, {"ok": False, "error": "非法工具名路径"})
                    return
                tname, nerr = self._extract_studio_tool_name(raw_name)
                if nerr or not tname:
                    self._send_json(400, {"ok": False, "error": nerr or "非法工具名"})
                    return
                body, err = self._read_json_body()
                if err is not None or body is None:
                    self._send_json(400, {"ok": False, "error": err or "bad request"})
                    return
                status, res = mgr.save_tool(
                    name=tname,
                    description=str(body.get("description", "")),
                    language=str(body.get("language", "py")),
                    code=str(body.get("code", "")),
                    input_schema=body.get("inputSchema"),
                    timeout=body.get("timeout", SCRIPT_DEFAULT_TIMEOUT),
                    enabled=bool(body.get("enabled", True)),
                    create_only=False,
                    reserved_names=hub.reserved_tool_names(),
                )
                if res.get("ok"):
                    hub.refresh_tools()
                self._send_json(status, res)
                return
            self._send_json(404, {"ok": False, "error": "not found"})

        def do_DELETE(self) -> None:
            path = urllib.parse.urlsplit(self.path).path
            if path.startswith("/api/studio/tools/"):
                if not self._check_loopback() or not self._check_auth():
                    return
                mgr = hub.script_manager
                if mgr is None:
                    self._send_json(503, {"ok": False, "error": "脚本工具引擎未启用"})
                    return
                raw_name = path[len("/api/studio/tools/") :]
                if "/" in raw_name:
                    self._send_json(400, {"ok": False, "error": "非法工具名路径"})
                    return
                tname, nerr = self._extract_studio_tool_name(raw_name)
                if nerr or not tname:
                    self._send_json(400, {"ok": False, "error": nerr or "非法工具名"})
                    return
                status, res = mgr.delete_tool(tname)
                if res.get("ok"):
                    hub.refresh_tools()
                self._send_json(status, res)
                return

            if not self._check_lan() or not self._check_auth():
                return
            if path == "/mcp":
                sid = self.headers.get("Mcp-Session-Id")
                if sid:
                    with sessions_lock:
                        sessions.pop(sid, None)
                self._send_empty(204)
                return
            self._send_json(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            path = urllib.parse.urlsplit(self.path).path

            # 脚本工作台写与执行接口（严格限制本机回环 + 密钥鉴权）
            if path.startswith("/api/studio/"):
                if not self._check_loopback() or not self._check_auth():
                    return
                mgr = hub.script_manager
                if mgr is None:
                    self._send_json(503, {"ok": False, "error": "脚本工具引擎未启用"})
                    return
                body, err = self._read_json_body()
                if err is not None or body is None:
                    self._send_json(400, {"ok": False, "error": err or "bad request"})
                    return

                if path == "/api/studio/tools":
                    status, res = mgr.save_tool(
                        name=str(body.get("name", "")),
                        description=str(body.get("description", "")),
                        language=str(body.get("language", "py")),
                        code=str(body.get("code", "")),
                        input_schema=body.get("inputSchema"),
                        timeout=body.get("timeout", SCRIPT_DEFAULT_TIMEOUT),
                        enabled=bool(body.get("enabled", True)),
                        create_only=True,
                        reserved_names=hub.reserved_tool_names(),
                    )
                    if res.get("ok"):
                        hub.refresh_tools()
                    self._send_json(status, res)
                    return

                if path == "/api/studio/tools/run":
                    tname = str(body.get("name") or "preview_script")
                    ok_n, nerr = validate_tool_name(tname)
                    if not ok_n:
                        self._send_json(400, {"ok": False, "error": nerr})
                        return
                    sec, terr = validate_timeout(body.get("timeout"), SCRIPT_DEFAULT_TIMEOUT)
                    if terr or sec is None:
                        self._send_json(400, {"ok": False, "error": terr})
                        return
                    args_obj = body.get("arguments")
                    if args_obj is None:
                        args_obj = {}
                    if not isinstance(args_obj, dict):
                        self._send_json(400, {"ok": False, "error": "arguments 必须是 JSON 对象"})
                        return
                    code = str(body.get("code", ""))
                    if not code.strip():
                        self._send_json(400, {"ok": False, "error": "脚本源码不能为空"})
                        return
                    run_res = mgr.run_source(
                        name=tname,
                        language=str(body.get("language", "py")),
                        code=code,
                        arguments=args_obj,
                        timeout=sec,
                    )
                    mcp_text = (
                        (run_res["stdout"].strip() or "(脚本执行完成，无输出)")
                        if run_res["ok"]
                        else (run_res["stderr"].strip() or f"exit={run_res['exit_code']}")
                    )
                    run_res["mcp_result"] = {
                        "content": [{"type": "text", "text": mcp_text}],
                        "isError": not run_res["ok"],
                    }
                    self._send_json(200, run_res)
                    return

                if path.startswith("/api/studio/tools/") and path.endswith("/toggle"):
                    raw_name = path[len("/api/studio/tools/") : -len("/toggle")]
                    if "/" in raw_name:
                        self._send_json(400, {"ok": False, "error": "非法工具名路径"})
                        return
                    tname, nerr = self._extract_studio_tool_name(raw_name)
                    if nerr or not tname:
                        self._send_json(400, {"ok": False, "error": nerr or "非法工具名"})
                        return
                    status, res = mgr.toggle_tool(tname, bool(body.get("enabled", True)))
                    if res.get("ok"):
                        hub.refresh_tools()
                    self._send_json(status, res)
                    return

                self._send_json(404, {"ok": False, "error": "not found"})
                return

            if not self._check_lan() or not self._check_auth():
                return
            body, err = self._read_json_body()
            if err is not None or body is None:
                self._send_json(400, {"ok": False, "error": err or "bad request"})
                return

            if path == "/mcp":
                self._handle_mcp_post(body)
                return

            if path == "/api/mcp/reload":
                if reload_callback is None:
                    self._send_json(200, {"ok": True, "tools_count": len(hub.refresh_tools()), "servers": hub.servers_summary()})
                else:
                    servers = reload_callback()
                    self._send_json(200, {"ok": True, "servers": servers})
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

    return ThreadingHTTPServer((host, port), McpHubHandler)


def load_config(config_path: Path) -> dict[str, Any]:
    if not config_path.exists():
        return {}
    with config_path.open("r", encoding="utf-8") as fp:
        data = json.load(fp)
    if not isinstance(data, dict):
        raise ValueError(f"配置文件格式错误: {config_path}")
    return data


def build_default_config_dict(port: int = DEFAULT_PORT, delay: int = DEFAULT_DELAY_SECONDS) -> dict[str, Any]:
    return {
        "host": DEFAULT_HOST,
        "port": port,
        "discovery_port": DEFAULT_DISCOVERY_PORT,
        "token": secrets.token_urlsafe(24),
        "default_delay_seconds": delay,
        "lan_only": True,
        "dry_run": False,
        "builtin_tools": {
            "power_control": {
                "enabled": True,
            }
        },
        "mcpServers": {},
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="COLO PLAY 标准 MCP Streamable HTTP Hub")
    parser.add_argument(
        "--config",
        default=str(Path(__file__).with_name("config.json")),
        help="配置文件路径（默认同目录 config.json）",
    )
    parser.add_argument("--host", default=None, help="监听地址（默认 0.0.0.0）")
    parser.add_argument("--port", type=int, default=None, help="监听端口（默认 18765）")
    parser.add_argument("--discovery-port", type=int, default=None, help="局域网 UDP 发现端口（默认 18767，0=禁用）")
    parser.add_argument("--token", default=None, help="覆盖配置中的共享密钥")
    parser.add_argument("--default-delay", type=int, default=None, help="默认关机延迟秒数（默认 5）")
    parser.add_argument("--dry-run", action="store_true", help="安全演练模式：绝不执行真实关机")
    parser.add_argument("--generate-config", action="store_true", help="生成带随机密钥的默认 config.json 后退出")
    parser.add_argument("--log-file", default=None, help="日志文件路径（可选）")
    args = parser.parse_args(argv)

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if args.log_file:
        handlers.append(logging.FileHandler(args.log_file, encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", handlers=handlers)

    cfg_path = Path(args.config)
    if args.generate_config:
        if cfg_path.exists():
            LOG.info("配置文件已存在: %s", cfg_path)
            return 0
        generated = build_default_config_dict(
            port=args.port or DEFAULT_PORT,
            delay=args.default_delay if args.default_delay is not None else DEFAULT_DELAY_SECONDS,
        )
        cfg_path.write_text(json.dumps(generated, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        LOG.info("已生成配置文件: %s (LAN IP: %s)", cfg_path, detect_lan_ip())
        return 0

    cfg = load_config(cfg_path)
    host = args.host or str(cfg.get("host", DEFAULT_HOST))
    port = args.port or int(cfg.get("port", DEFAULT_PORT))
    discovery_port = (
        args.discovery_port
        if args.discovery_port is not None
        else int(cfg.get("discovery_port", DEFAULT_DISCOVERY_PORT))
    )
    token = args.token or os.environ.get("PC_POWER_TOKEN") or str(cfg.get("token", ""))
    default_delay = (
        args.default_delay
        if args.default_delay is not None
        else int(cfg.get("default_delay_seconds", DEFAULT_DELAY_SECONDS))
    )
    lan_only = bool(cfg.get("lan_only", True))
    dry_run = bool(args.dry_run or cfg.get("dry_run", False))
    builtin_power = bool(cfg.get("builtin_tools", {}).get("power_control", {}).get("enabled", True))
    mcp_servers = cfg.get("mcpServers") if isinstance(cfg.get("mcpServers"), dict) else {}

    if not token or token == "CHANGE_ME_TO_A_RANDOM_SECRET":
        LOG.error("缺少有效安全密钥！请先运行 `python mcp_hub.py --generate-config` 或在 %s 设置至少 8 位随机 token。", cfg_path)
        return 2

    controller = PowerController(dry_run=dry_run, default_delay=default_delay)
    aggregator = McpAggregator(
        power_controller=controller,
        builtin_power_enabled=builtin_power,
        mcp_servers=mcp_servers,
    )

    def reload_from_disk() -> list[dict[str, Any]]:
        new_cfg = load_config(cfg_path)
        aggregator.builtin_power_enabled = bool(
            new_cfg.get("builtin_tools", {}).get("power_control", {}).get("enabled", True)
        )
        new_servers = new_cfg.get("mcpServers") if isinstance(new_cfg.get("mcpServers"), dict) else {}
        aggregator.configure_servers(new_servers)
        aggregator.refresh_tools()
        return aggregator.servers_summary()

    server = create_hub_server(
        host=host,
        port=port,
        token=token,
        controller=controller,
        aggregator=aggregator,
        lan_only=lan_only,
        reload_callback=reload_from_disk,
    )

    responder: Optional[LanDiscoveryResponder] = None
    if discovery_port > 0:
        try:
            responder = LanDiscoveryResponder(
                udp_port=discovery_port,
                http_port=port,
                aggregator=aggregator,
                lan_only=lan_only,
            )
            responder.start()
            LOG.info("局域网 UDP 自动发现已启动: UDP %d", discovery_port)
        except OSError as exc:
            LOG.warning("启动 UDP 自动发现失败 (端口 %d): %s", discovery_port, exc)

    lan_ip = detect_lan_ip()
    tools = aggregator.refresh_tools()
    LOG.info(
        "COLO PLAY MCP Hub 已启动: mcp_url=http://%s:%d/mcp studio_url=http://127.0.0.1:%d/ tools=%d lan_only=%s dry_run=%s",
        lan_ip,
        port,
        port,
        len(tools),
        lan_only,
        dry_run,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        LOG.info("收到退出信号，正在停止 MCP Hub...")
    finally:
        if responder:
            responder.stop()
        aggregator.close()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
