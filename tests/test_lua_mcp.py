"""ColoX Lua 插件编译、ROM 完整性检查与 MCP 协议单元测试。

当环境变量 COLOX_TOOL 或本地 tools/coloXtool_win32/coloXtool.exe 存在时：
  1. 使用官方 coloXtool.exe -b 编译 plugin/play_xiaozhi_pc.clx，校验 coloX-4 ROM 头、
     zlib 压缩 Lua 5.4 字节码结构以及体积上限（< 74 KB）。
  2. 在无窗口 SDL 虚拟驱动（SDL_VIDEODRIVER=dummy / SDL_AUDIODRIVER=dummy）下运行
     tests/run_lua_tests.clx，直接用真实 ColoX Lua 5.4 VM 验证 lan_http、pc_control、
     mcp.lua 的全部 JSON-RPC 2.0 行为。
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_DIR = REPO_ROOT / "plugin"
TESTS_DIR = REPO_ROOT / "tests"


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
                # 确认均为合法 UTF-8
                target.read_text(encoding="utf-8")
                includes.append(rel)

        self.assertIn("lib/colox_net.lua", includes)
        self.assertIn("lib/colox_ws.lua", includes)
        self.assertIn("src/mcp.lua", includes)
        self.assertIn("src/pc_control.lua", includes)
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
            # 清理 coloXtool 在源目录顺带产出的 .clx.rom
            sidecar = PLUGIN_DIR / "play_xiaozhi_pc.clx.rom"
            if sidecar.exists():
                sidecar.unlink()

            self.assertEqual(proc.returncode, 0, f"编译失败:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
            self.assertTrue(out_rom.is_file(), "未生成 .rom 文件")
            rom_bytes = out_rom.read_bytes()
            # 校验 coloX-4 ROM 头与体积限制（< 74 KB）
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


if __name__ == "__main__":
    unittest.main()
