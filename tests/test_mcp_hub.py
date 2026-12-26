"""标准 MCP Streamable HTTP Hub 端到端测试（聚合 stdio + 上游 HTTP SSE + 内置干跑关机 + UDP 自动发现）。"""

from __future__ import annotations

import json
import shutil
import socket
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "pc_agent"))

import mcp_hub as hub  # noqa: E402
import script_tools as st  # noqa: E402


def start_mock_upstream_http_mcp() -> tuple[ThreadingHTTPServer, int, threading.Thread]:
    """启动一个支持 SSE (text/event-stream) 与 Mcp-Session-Id 的标准上游 MCP HTTP 服务。"""

    class UpstreamHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            if self.headers.get("Authorization") != "Bearer upstream-secret":
                self.send_response(401)
                self.end_headers()
                return
            cl = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(cl).decode("utf-8"))
            method = body.get("method")
            req_id = body.get("id")
            if req_id is None or (isinstance(method, str) and method.startswith("notifications/")):
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return

            if method == "initialize":
                payload = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "mock-upstream-http", "version": "1.0.0"},
                    },
                }
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Mcp-Session-Id", "up-sess-001")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if method == "tools/list":
                payload = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "tools": [
                            {
                                "name": "ping_remote",
                                "description": "上游 HTTP MCP 测试工具",
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {"tag": {"type": "string"}},
                                },
                            }
                        ]
                    },
                }
            elif method == "tools/call":
                args = (body.get("params") or {}).get("arguments") or {}
                payload = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"upstream-sse:{args.get('tag', 'ok')}"}],
                        "isError": False,
                    },
                }
            else:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "not found"}}

            # 使用标准 Streamable HTTP SSE 格式返回，验证 SSE 解析能力
            sse = f"event: message\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Mcp-Session-Id", "up-sess-001")
            self.send_header("Content-Length", str(len(sse)))
            self.end_headers()
            self.wfile.write(sse)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), UpstreamHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port, t


class TestStandardMcpHub(unittest.TestCase):
    def setUp(self) -> None:
        self.token = "hub_secret_token_2026"
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tools_dir = Path(self.tmpdir.name) / "custom_tools"
        shutil.copytree(
            REPO_ROOT / "pc_agent" / "custom_tools",
            self.tools_dir,
            ignore=shutil.ignore_patterns(".cache", "__pycache__"),
        )
        self.up_srv, self.up_port, self.up_thread = start_mock_upstream_http_mcp()
        self.controller = hub.PowerController(dry_run=True, default_delay=5)
        self.script_mgr = st.ScriptToolManager(self.tools_dir, dry_run=True, default_delay=5)
        self.aggregator = hub.McpAggregator(
            power_controller=self.controller,
            mcp_servers={
                "demo_stdio": {
                    "transport": "stdio",
                    "command": sys.executable,
                    "args": [str(REPO_ROOT / "tests" / "mock_stdio_mcp_server.py")],
                    "tool_prefix": "demo_",
                    "enabled": True,
                },
                "remote_http": {
                    "transport": "http",
                    "url": f"http://127.0.0.1:{self.up_port}/mcp",
                    "headers": {"Authorization": "Bearer upstream-secret"},
                    "tool_prefix": "up_",
                    "enabled": True,
                },
                "disabled_one": {
                    "transport": "stdio",
                    "command": "nonexistent_binary",
                    "enabled": False,
                },
            },
            script_manager=self.script_mgr,
        )
        self.server = hub.create_hub_server(
            host="127.0.0.1",
            port=0,
            token=self.token,
            controller=self.controller,
            aggregator=self.aggregator,
            lan_only=True,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.aggregator.close()
        self.up_srv.shutdown()
        self.up_srv.server_close()
        self.up_thread.join(timeout=3)
        self.tmpdir.cleanup()

    def _mcp_post(
        self,
        payload: dict,
        *,
        token: str | None = None,
        use_bearer: bool = True,
        session_id: str | None = None,
    ) -> tuple[int, dict[str, str], dict | None]:
        url = f"http://127.0.0.1:{self.port}/mcp"
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if token is not None:
            if use_bearer:
                headers["Authorization"] = f"Bearer {token}"
            else:
                headers["X-Auth-Token"] = token
        if session_id:
            headers["Mcp-Session-Id"] = session_id
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, {k.lower(): v for k, v in resp.headers.items()}, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8")
            return exc.code, {k.lower(): v for k, v in exc.headers.items()}, (json.loads(raw) if raw else None)

    def test_mcp_streamable_http_full_aggregation_and_routing(self) -> None:
        # 1. 未鉴权必须拒绝
        status, _, _ = self._mcp_post({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(status, 401)

        # 2. initialize 握手并获取 Mcp-Session-Id
        status, hdrs, body = self._mcp_post(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "capabilities": {}},
            },
            token=self.token,
            use_bearer=True,
        )
        self.assertEqual(status, 200)
        assert body is not None
        self.assertEqual(body["result"]["protocolVersion"], "2024-11-05")
        sid = hdrs.get("mcp-session-id")
        self.assertTrue(sid)

        # 3. notifications/initialized 返回 202
        status, _, notif_body = self._mcp_post(
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            token=self.token,
            session_id=sid,
        )
        self.assertEqual(status, 202)
        self.assertIsNone(notif_body)

        # 4. tools/list 聚合：内置关机工具 + stdio MCP 工具 + 上游 HTTP MCP 工具
        status, _, list_resp = self._mcp_post(
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            token=self.token,
            use_bearer=False,
            session_id=sid,
        )
        self.assertEqual(status, 200)
        assert list_resp is not None
        names = {t["name"] for t in list_resp["result"]["tools"]}
        self.assertTrue(
            {"shutdown_pc", "cancel_shutdown", "get_pc_status", "demo_echo_note", "demo_get_weather", "up_ping_remote"}.issubset(
                names
            )
        )

        # 5. tools/call -> 外部 stdio MCP
        status, _, r_stdio = self._mcp_post(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "demo_echo_note", "arguments": {"text": "hello-coloplay"}},
            },
            token=self.token,
            session_id=sid,
        )
        self.assertEqual(status, 200)
        assert r_stdio is not None
        self.assertFalse(r_stdio["result"]["isError"])
        self.assertEqual(r_stdio["result"]["content"][0]["text"], "stdio-echo:hello-coloplay")

        # 6. tools/call -> 外部上游 HTTP (SSE) MCP
        status, _, r_http = self._mcp_post(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "up_ping_remote", "arguments": {"tag": "from-hub"}},
            },
            token=self.token,
            session_id=sid,
        )
        self.assertEqual(status, 200)
        assert r_http is not None
        self.assertFalse(r_http["result"]["isError"])
        self.assertEqual(r_http["result"]["content"][0]["text"], "upstream-sse:from-hub")

        # 7. tools/call -> 内置干跑关机 & 取消关机（绝不真正关机）
        status, _, r_sd = self._mcp_post(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "shutdown_pc", "arguments": {"delay_seconds": 8}},
            },
            token=self.token,
            session_id=sid,
        )
        self.assertEqual(status, 200)
        assert r_sd is not None
        self.assertFalse(r_sd["result"]["isError"])
        self.assertIn("演练模式", r_sd["result"]["content"][0]["text"])

        status, _, r_cancel = self._mcp_post(
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {"name": "cancel_shutdown", "arguments": {}},
            },
            token=self.token,
            session_id=sid,
        )
        self.assertEqual(status, 200)
        assert r_cancel is not None
        self.assertFalse(r_cancel["result"]["isError"])

        # 8. DELETE /mcp 销毁会话后，再用旧 Mcp-Session-Id 应返回 404
        del_req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/mcp",
            headers={"Authorization": f"Bearer {self.token}", "Mcp-Session-Id": sid or ""},
            method="DELETE",
        )
        with urllib.request.urlopen(del_req, timeout=5) as resp:
            self.assertEqual(resp.status, 204)

        status, _, _ = self._mcp_post(
            {"jsonrpc": "2.0", "id": 7, "method": "ping", "params": {}},
            token=self.token,
            session_id=sid,
        )
        self.assertEqual(status, 404)

    def test_lan_udp_discovery_responder_never_leaks_token(self) -> None:
        self.aggregator.refresh_tools()
        responder = hub.LanDiscoveryResponder(
            udp_port=0,
            http_port=self.port,
            aggregator=self.aggregator,
            lan_only=True,
            advertise_host="192.168.1.99",
        )
        udp_port = responder.start()
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as cli:
                cli.settimeout(3.0)
                cli.sendto(b'{"type":"coloplay_mcp_discover","v":1}', ("127.0.0.1", udp_port))
                data, _ = cli.recvfrom(1024)
            msg = json.loads(data.decode("utf-8"))
            self.assertEqual(msg["type"], "coloplay_mcp_announce")
            self.assertEqual(msg["mcp_url"], f"http://192.168.1.99:{self.port}/mcp")
            self.assertGreaterEqual(msg["tools_count"], 6)
            self.assertNotIn("token", msg)
            self.assertNotIn(self.token, data.decode("utf-8"))
        finally:
            responder.stop()

    def test_detect_real_physical_lan_ip_excludes_virtual_adapters(self) -> None:
        # 1. 排除 mihomo 198.18.0.1、Tailscale 100.64/10、APIPA 169.254/16、回环 127/8
        self.assertFalse(hub.is_usable_lan_ip("198.18.0.1"))
        self.assertFalse(hub.is_usable_lan_ip("198.19.255.1"))
        self.assertFalse(hub.is_usable_lan_ip("100.64.0.5"))
        self.assertFalse(hub.is_usable_lan_ip("100.100.1.2"))
        self.assertFalse(hub.is_usable_lan_ip("169.254.179.143"))
        self.assertFalse(hub.is_usable_lan_ip("127.0.0.1"))
        self.assertTrue(hub.is_usable_lan_ip("192.168.50.3"))
        self.assertTrue(hub.is_usable_lan_ip("10.0.0.8"))

        # 2. 解析含 mihomo + WSL vEthernet + 以太网 + WLAN 的 Windows ipconfig 输出，确保选出物理网关网卡 192.168.50.3
        sample_ipconfig = """
Windows IP 配置

未知适配器 mihomo:

   IPv4 地址 . . . . . . . . . . . . : 198.18.0.1
   子网掩码  . . . . . . . . . . . . : 255.255.255.252
   默认网关. . . . . . . . . . . . . : 198.18.0.2

以太网适配器 vEthernet (WSL (Hyper-V firewall)):

   IPv4 地址 . . . . . . . . . . . . : 172.29.144.1
   子网掩码  . . . . . . . . . . . . : 255.255.240.0
   默认网关. . . . . . . . . . . . . :

无线局域网适配器 WLAN:

   IPv4 地址 . . . . . . . . . . . . : 192.168.50.59
   子网掩码  . . . . . . . . . . . . : 255.255.255.0
   默认网关. . . . . . . . . . . . . : 192.168.50.1

以太网适配器 以太网:

   IPv4 地址 . . . . . . . . . . . . : 192.168.50.3
   子网掩码  . . . . . . . . . . . . : 255.255.255.0
   默认网关. . . . . . . . . . . . . : 198.18.0.2
   默认网关. . . . . . . . . . . . . : 192.168.50.1
"""
        parsed = hub.parse_windows_ipconfig(sample_ipconfig)
        # 加上 host 兜底模拟 WSL IP 重复出现，确保依然被过滤
        parsed.append({"interface": "host", "ip": "172.29.144.1", "has_gateway": False})
        ranked = hub.select_lan_candidates(parsed)
        ips = [x["ip"] for x in ranked]
        self.assertEqual(ips, ["192.168.50.3", "192.168.50.59"])
        self.assertTrue(ranked[0]["has_gateway"])

        # 3. 确认本机实测 detect_lan_ip() 不会选出 mihomo 198.18.x.x
        detected = hub.detect_lan_ip()
        self.assertFalse(detected.startswith("198.18."), f"错误选出了 mihomo 虚拟 IP: {detected}")
        self.assertFalse(detected.startswith("198.19."), f"错误选出了代理虚拟 IP: {detected}")


if __name__ == "__main__":
    unittest.main()
