"""ColoX Lua 插件编译、ROM 完整性检查与无窗口 Lua 5.4 VM 单元测试。"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = REPO_ROOT / "plugin"
TESTS_DIR = REPO_ROOT / "tests"
sys.path.insert(0, str(REPO_ROOT / "pc_agent"))

import mcp_hub as hub  # noqa: E402
import script_tools as st  # noqa: E402


def find_colox_tool() -> Path | None:
    env_tool = os.environ.get("COLOX_TOOL")
    if env_tool and Path(env_tool).is_file():
        return Path(env_tool)
    local_tool = REPO_ROOT / "tools" / "coloXtool_win32" / "coloXtool.exe"
    if local_tool.is_file():
        return local_tool
    return None


class TestPluginStaticIntegrity(unittest.TestCase):
    def test_clx_includes_exist_and_utf8(self) -> None:
        clx_path = PLUGIN_DIR / "play_xiaozhi_pc.clx"
        self.assertTrue(clx_path.is_file(), "缺少入口文件 plugin/play_xiaozhi_pc.clx")
        content = clx_path.read_text(encoding="utf-8")
        self.assertTrue(content.startswith("coloX-4\n") or content.startswith("coloX-4\r\n"))

        includes = []
        for line in content.splitlines():
            if line.startswith("#include "):
                rel = line[len("#include ") :].strip()
                target = PLUGIN_DIR / rel
                self.assertTrue(target.is_file(), f"#include 目标不存在: {rel}")
                target.read_text(encoding="utf-8")
                includes.append(rel)

        self.assertIn("lib/colox_net.lua", includes)
        self.assertIn("lib/colox_ws.lua", includes)
        self.assertIn("src/mcp_client.lua", includes)
        self.assertIn("src/mcp.lua", includes)
        self.assertIn("src/config_web.lua", includes)
        self.assertIn("src/xiaozhi_app.lua", includes)


class TestColoXCompileAndLuaRuntime(unittest.TestCase):
    def setUp(self) -> None:
        self.tool = find_colox_tool()
        if self.tool is None:
            self.skipTest("未设置 COLOX_TOOL 且未找到 tools/coloXtool_win32/coloXtool.exe")

    def test_compile_plugin_to_valid_rom(self) -> None:
        assert self.tool is not None
        with tempfile.TemporaryDirectory() as tmpdir:
            out_rom = Path(tmpdir) / "play_xiaozhi_pc.rom"
            proc = subprocess.run(
                [
                    str(self.tool),
                    "-d",
                    str(PLUGIN_DIR) + os.sep,
                    "-r",
                    "play_xiaozhi_pc.clx",
                    "-b",
                    str(out_rom),
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            sidecar = PLUGIN_DIR / "play_xiaozhi_pc.clx.rom"
            if sidecar.exists():
                sidecar.unlink()

            self.assertEqual(proc.returncode, 0, f"编译失败:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
            self.assertTrue(out_rom.is_file(), "未生成 .rom 文件")
            rom_bytes = out_rom.read_bytes()
            self.assertTrue(rom_bytes.startswith(b"coloX-4\x00"))
            self.assertLess(len(rom_bytes), 74 * 1024, f"ROM 体积超出 coloX-4 上限: {len(rom_bytes)}")

            # 校验内嵌 zlib 压缩 Lua 5.4 字节码（coloX-4 固定 268 字节头后紧跟 zlib 流）
            self.assertGreater(len(rom_bytes), 268, "ROM 长度小于 268 字节头")
            bytecode = zlib.decompress(rom_bytes[268:])
            self.assertTrue(bytecode.startswith(b"\x1bLua\x54\x00"), "解压后不是合法 Lua 5.4 字节码")

    def test_run_lua_mcp_unit_tests_in_colox_vm(self) -> None:
        assert self.tool is not None
        env = os.environ.copy()
        env["SDL_VIDEODRIVER"] = "dummy"
        env["SDL_AUDIODRIVER"] = "dummy"

        proc = subprocess.Popen(
            [
                str(self.tool),
                "-d",
                str(TESTS_DIR) + os.sep,
                "-r",
                "run_lua_tests.clx",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        lines: list[str] = []
        passed_marker = False
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                lines.append(line.rstrip("\r\n"))
                if "ALL_LUA_MCP_TESTS_PASSED" in line or "LUA_MCP_TESTS_FAILED" in line:
                    passed_marker = "ALL_LUA_MCP_TESTS_PASSED" in line
                    break
        finally:
            if proc.stdout is not None:
                proc.stdout.close()
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
            sidecar = TESTS_DIR / "run_lua_tests.clx.rom"
            if sidecar.exists():
                sidecar.unlink()

        output = "\n".join(lines)
        self.assertTrue(passed_marker, f"ColoX Lua VM 单元测试未通过:\n{output}")

    def test_real_network_config_mode_e2e_in_colox_vm(self) -> None:
        """真实 usemod('net') 端到端测试：进配置页 -> 真实 TCP HTTP 8080/临时端口 -> 真实 UDP 发现 -> POST 保存 -> 退出。"""
        assert self.tool is not None

        # 分配临时可用 TCP 端口供 ColoX 内置 Web 配置页使用
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            http_port = int(s.getsockname()[1])

        # 启动真实 PC 端 UDP 自动发现应答器（临时 UDP 端口）
        ctrl = hub.PowerController(dry_run=True, default_delay=5)
        agg = hub.McpAggregator(power_controller=ctrl, builtin_power_enabled=True)
        agg.refresh_tools()
        responder = hub.LanDiscoveryResponder(
            udp_port=0,
            http_port=18765,
            aggregator=agg,
            lan_only=True,
            advertise_host="192.168.50.10",
        )
        udp_port = responder.start()

        env = os.environ.copy()
        env["SDL_VIDEODRIVER"] = "dummy"
        env["SDL_AUDIODRIVER"] = "dummy"

        proc = subprocess.Popen(
            [
                str(self.tool),
                "-d",
                str(TESTS_DIR) + os.sep,
                "-r",
                "run_config_mode_e2e.clx",
                "-a",
                f"{http_port},{udp_port}",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        lines: list[str] = []
        all_passed = False
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                stripped = line.rstrip("\r\n")
                lines.append(stripped)
                if "E2E_CONFIG_FAIL" in stripped or "E2E_TIMEOUT" in stripped:
                    break
                if f"E2E_CONFIG_READY port={http_port}" in stripped:
                    # 1. 真实浏览器访问 GET / 获取中文配置页
                    with urllib.request.urlopen(f"http://127.0.0.1:{http_port}/", timeout=5) as r:
                        html = r.read().decode("utf-8")
                        self.assertEqual(r.status, 200)
                        self.assertIn("COLO PLAY 小智 MCP 配置", html)

                    # 2. 真实请求 GET /api/discover，验证 ColoX VM 通过真实 UDP 发现了我们的应答器
                    with urllib.request.urlopen(f"http://127.0.0.1:{http_port}/api/discover", timeout=5) as r:
                        disc = json.loads(r.read().decode("utf-8"))
                        self.assertTrue(disc["ok"])
                        self.assertGreaterEqual(len(disc["hubs"]), 1, f"未通过真实 UDP 发现 Hub: {disc}")
                        self.assertEqual(disc["hubs"][0]["mcp_url"], "http://192.168.50.10:18765/mcp")

                    # 3. 真实 POST /api/save 保存配置到 xz.cfg，触发 VM 校验并退出配置页
                    save_req = urllib.request.Request(
                        f"http://127.0.0.1:{http_port}/api/save",
                        data=json.dumps(
                            {"mcp_url": "http://192.168.50.10:18765/mcp", "mcp_token": "e2e_token_123"}
                        ).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(save_req, timeout=5) as r:
                        saved = json.loads(r.read().decode("utf-8"))
                        self.assertTrue(saved["ok"])
                if "E2E_CONFIG_ALL_PASSED" in stripped:
                    all_passed = True
                    break
        finally:
            if proc.stdout is not None:
                proc.stdout.close()
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
            responder.stop()
            agg.close()
            for cleanup in (TESTS_DIR / "run_config_mode_e2e.clx.rom", TESTS_DIR / "xiaozhi.cfg"):
                if cleanup.exists():
                    cleanup.unlink()

        self.assertTrue(all_passed, f"真实网络配置页端到端测试失败:\n" + "\n".join(lines))

    def test_real_xiaozhi_ws_mcp_full_wire_protocol_e2e(self) -> None:
        """真实 ColoX VM + 真实模拟 xiaozhi.me WebSocket + 真实 MCP Hub (dry-run) 全协议抓包校验。"""
        assert self.tool is not None

        def _recv_exact(conn: socket.socket, n: int) -> bytes:
            buf = bytearray()
            while len(buf) < n:
                chunk = conn.recv(n - len(buf))
                if not chunk:
                    raise EOFError("ws closed")
                buf.extend(chunk)
            return bytes(buf)

        def _ws_read_text(conn: socket.socket) -> str:
            while True:
                b0, b1 = _recv_exact(conn, 2)
                op = b0 & 0x0F
                masked = (b1 & 0x80) != 0
                plen = b1 & 0x7F
                if plen == 126:
                    plen = struct.unpack("!H", _recv_exact(conn, 2))[0]
                elif plen == 127:
                    plen = struct.unpack("!Q", _recv_exact(conn, 8))[0]
                mask = _recv_exact(conn, 4) if masked else b""
                data = _recv_exact(conn, plen)
                if masked:
                    data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
                if op == 0x1:
                    return data.decode("utf-8")
                if op == 0x9:
                    # reply pong
                    _ws_send_frame(conn, 0xA, data)
                elif op == 0x8:
                    raise EOFError("peer close")
                # ignore binary Opus audio frames (op == 0x2)

        def _ws_send_frame(conn: socket.socket, op: int, payload: bytes) -> None:
            hdr = bytearray([0x80 | op])
            n = len(payload)
            if n < 126:
                hdr.append(n)
            elif n <= 0xFFFF:
                hdr.append(126)
                hdr.extend(struct.pack("!H", n))
            else:
                hdr.append(127)
                hdr.extend(struct.pack("!Q", n))
            conn.sendall(bytes(hdr) + payload)

        def _ws_send_json(conn: socket.socket, obj: dict) -> None:
            _ws_send_frame(conn, 0x1, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

        # 1. 启动真实 PC 端 MCP Hub（--dry-run 演练模式，加载全部默认脚本工具）
        tmpdir = tempfile.TemporaryDirectory()
        tools_dir = Path(tmpdir.name) / "custom_tools"
        shutil.copytree(
            REPO_ROOT / "pc_agent" / "custom_tools",
            tools_dir,
            ignore=shutil.ignore_patterns(".cache", "__pycache__"),
        )
        hub_token = "wire_e2e_secret_tok"
        ctrl = hub.PowerController(dry_run=True, default_delay=5)
        mgr = st.ScriptToolManager(tools_dir, dry_run=True, default_delay=5)
        agg = hub.McpAggregator(power_controller=ctrl, mcp_servers={}, script_manager=mgr)
        hub_srv = hub.create_hub_server(
            host="127.0.0.1", port=0, token=hub_token, controller=ctrl, aggregator=agg, lan_only=True
        )
        hub_port = hub_srv.server_address[1]
        hub_thread = threading.Thread(target=hub_srv.serve_forever, daemon=True)
        hub_thread.start()

        # 2. 启动模拟 xiaozhi.me 的原生 RFC6455 WebSocket 服务端
        ws_result: dict[str, object] = {"ok": False, "error": None, "frames": [], "tools": []}
        ws_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        ws_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        ws_sock.bind(("127.0.0.1", 0))
        ws_sock.listen(1)
        ws_sock.settimeout(15.0)
        ws_port = ws_sock.getsockname()[1]

        def _ws_server_run() -> None:
            try:
                conn, _ = ws_sock.accept()
                conn.settimeout(12.0)
                with conn:
                    req = b""
                    while b"\r\n\r\n" not in req:
                        chunk = conn.recv(1024)
                        if not chunk:
                            raise RuntimeError("empty upgrade")
                        req += chunk
                    key = ""
                    for ln in req.decode("utf-8", errors="replace").split("\r\n"):
                        if ln.lower().startswith("sec-websocket-key:"):
                            key = ln.split(":", 1)[1].strip()
                    accept = base64.b64encode(
                        hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
                    ).decode("ascii")
                    conn.sendall(
                        (
                            "HTTP/1.1 101 Switching Protocols\r\n"
                            "Upgrade: websocket\r\n"
                            "Connection: Upgrade\r\n"
                            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                        ).encode("ascii")
                    )

                    # Step A: 收客户端 hello，校验 features.mcp == True
                    hello_raw = _ws_read_text(conn)
                    ws_result["frames"].append(("client_hello", hello_raw))  # type: ignore[union-attr]
                    hello = json.loads(hello_raw)
                    assert hello["type"] == "hello" and hello["features"]["mcp"] is True, hello

                    # Step B: 下发服务端 hello (24000Hz) + 等待客户端 listen
                    sid = "xz_wire_sess_001"
                    _ws_send_json(
                        conn,
                        {
                            "type": "hello",
                            "transport": "websocket",
                            "session_id": sid,
                            "audio_params": {"format": "opus", "sample_rate": 24000, "channels": 1, "frame_duration": 60},
                        },
                    )

                    def _recv_mcp_reply(expected_id: object) -> tuple[str, dict]:
                        while True:
                            raw = _ws_read_text(conn)
                            msg = json.loads(raw)
                            if msg.get("type") == "mcp":
                                assert msg.get("session_id") == sid, f"bad session_id: {msg}"
                                assert msg["payload"].get("id") == expected_id, f"unexpected id: {msg}"
                                return raw, msg

                    # Step C: mcp initialize
                    _ws_send_json(
                        conn,
                        {
                            "type": "mcp",
                            "session_id": sid,
                            "payload": {
                                "jsonrpc": "2.0",
                                "id": 1,
                                "method": "initialize",
                                "params": {"protocolVersion": "2024-11-05", "capabilities": {}},
                            },
                        },
                    )
                    init_raw, init_msg = _recv_mcp_reply(1)
                    ws_result["frames"].append(("mcp_init", init_raw))  # type: ignore[union-attr]
                    assert init_msg["payload"]["result"]["protocolVersion"] == "2024-11-05"
                    assert isinstance(init_msg["payload"]["result"]["capabilities"]["tools"], dict)

                    # Step D: notifications/initialized
                    _ws_send_json(
                        conn,
                        {"type": "mcp", "session_id": sid, "payload": {"jsonrpc": "2.0", "method": "notifications/initialized"}},
                    )

                    # Step E: tools/list 分页拉取（首次带空字符串 cursor=""，对齐 78/xiaozhi-esp32）
                    all_tools: list[dict] = []
                    cursor: str | None = ""
                    req_id = 10
                    while True:
                        req_id += 1
                        _ws_send_json(
                            conn,
                            {
                                "type": "mcp",
                                "session_id": sid,
                                "payload": {"jsonrpc": "2.0", "id": req_id, "method": "tools/list", "params": {"cursor": cursor}},
                            },
                        )
                        list_raw, list_msg = _recv_mcp_reply(req_id)
                        ws_result["frames"].append((f"mcp_list_{req_id}", list_raw))  # type: ignore[union-attr]
                        assert len(list_raw.encode("utf-8")) <= 1600, f"page too big for single ESP32 TLS frame: {len(list_raw)}"
                        res = list_msg["payload"]["result"]
                        assert isinstance(res["tools"], list) and len(res["tools"]) >= 1, res
                        for t in res["tools"]:
                            schema = t["inputSchema"]
                            assert schema["type"] == "object"
                            assert isinstance(schema["properties"], dict), f"properties must be dict: {t}"
                            if "required" in schema:
                                assert isinstance(schema["required"], list) and len(schema["required"]) > 0, f"bad required: {t}"
                            all_tools.append(t)
                        if "nextCursor" in res:
                            assert isinstance(res["nextCursor"], str) and len(res["nextCursor"]) > 0
                            cursor = res["nextCursor"]
                        else:
                            break

                    ws_result["tools"] = [t["name"] for t in all_tools]

                    # Step F: tools/call shutdown_pc (严格 dry-run 演练，绝不真关机！)
                    _ws_send_json(
                        conn,
                        {
                            "type": "mcp",
                            "session_id": sid,
                            "payload": {
                                "jsonrpc": "2.0",
                                "id": 99,
                                "method": "tools/call",
                                "params": {"name": "shutdown_pc", "arguments": {"delay_seconds": 10}},
                            },
                        },
                    )
                    call_raw, call_msg = _recv_mcp_reply(99)
                    ws_result["frames"].append(("mcp_call_shutdown", call_raw))  # type: ignore[union-attr]
                    call_res = call_msg["payload"]["result"]
                    assert call_res["isError"] is False, call_res
                    assert "演练模式" in call_res["content"][0]["text"], call_res
                    assert "10" in call_res["content"][0]["text"], call_res
                    ws_result["ok"] = True
            except Exception as exc:
                ws_result["error"] = f"{type(exc).__name__}: {exc}"

        ws_thread = threading.Thread(target=_ws_server_run, daemon=True)
        ws_thread.start()

        env = os.environ.copy()
        env["SDL_VIDEODRIVER"] = "dummy"
        env["SDL_AUDIODRIVER"] = "dummy"
        proc = subprocess.Popen(
            [
                str(self.tool),
                "-d",
                str(TESTS_DIR) + os.sep,
                "-r",
                "run_xiaozhi_mcp_wire_e2e.clx",
                "-a",
                f"{ws_port},{hub_port},{hub_token}",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )
        try:
            ws_thread.join(timeout=15.0)
        finally:
            if proc.stdout is not None:
                proc.stdout.close()
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
            ws_sock.close()
            hub_srv.shutdown()
            hub_srv.server_close()
            hub_thread.join(timeout=3)
            agg.close()
            tmpdir.cleanup()
            for cleanup in (TESTS_DIR / "run_xiaozhi_mcp_wire_e2e.clx.rom", TESTS_DIR / "xiaozhi.cfg"):
                if cleanup.exists():
                    cleanup.unlink()

        self.assertTrue(ws_result["ok"], f"真实 WS-MCP 抓包测试失败: {ws_result}")
        names = set(ws_result["tools"])  # type: ignore[arg-type]
        self.assertTrue(
            {"set_volume", "get_device_info", "shutdown_pc", "cancel_shutdown", "get_pc_status", "get_local_time"}.issubset(
                names
            ),
            f"未拉全全部工具: {names}",
        )


if __name__ == "__main__":
    unittest.main()
