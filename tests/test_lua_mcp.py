"""ColoX Lua 插件编译、ROM 完整性检查与无窗口 Lua 5.4 VM 单元测试。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
import urllib.request
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = REPO_ROOT / "plugin"
TESTS_DIR = REPO_ROOT / "tests"
sys.path.insert(0, str(REPO_ROOT / "pc_agent"))

import mcp_hub as hub  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
