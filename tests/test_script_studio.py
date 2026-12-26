"""可视化脚本 MCP 工作台与 Python/Go/Node.js 自定义脚本引擎全链路安全测试。"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "pc_agent"))

import mcp_hub as hub  # noqa: E402
import script_tools as st  # noqa: E402


class TestScriptStudioAndRuntimes(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tools_dir = Path(self.tmpdir.name) / "custom_tools"
        self.token = "studio_secret_token_9988"
        self.script_mgr = st.ScriptToolManager(self.tools_dir)
        self.controller = hub.PowerController(dry_run=True, default_delay=5)
        self.aggregator = hub.McpAggregator(
            power_controller=self.controller,
            builtin_power_enabled=True,
            mcp_servers={},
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
        self.tmpdir.cleanup()

    def _req(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        *,
        token: str | None = None,
    ) -> tuple[int, dict | str]:
        url = f"http://127.0.0.1:{self.port}{path}"
        headers: dict[str, str] = {"Accept": "application/json"}
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        raw = None
        if body is not None:
            raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=raw, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                text = resp.read().decode("utf-8")
                ct = resp.headers.get("Content-Type", "")
                return resp.status, (json.loads(text) if "json" in ct else text)
        except urllib.error.HTTPError as exc:
            text = exc.read().decode("utf-8")
            try:
                return exc.code, json.loads(text)
            except json.JSONDecodeError:
                return exc.code, text

    def _mcp_rpc(self, method: str, params: dict) -> dict:
        code, body = self._req(
            "POST",
            "/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            token=self.token,
        )
        self.assertEqual(code, 200)
        assert isinstance(body, dict)
        return body

    def test_studio_static_pages_never_leak_token(self) -> None:
        for path, marker in [
            ("/", "COLO PLAY MCP 脚本工作台"),
            ("/studio", "COLO PLAY MCP 脚本工作台"),
            ("/studio/style.css", "--accent"),
            ("/studio/app.js", "coloplay_studio_token"),
        ]:
            code, content = self._req("GET", path)
            self.assertEqual(code, 200, f"{path} failed")
            assert isinstance(content, str)
            self.assertIn(marker, content)
            self.assertNotIn(self.token, content)

    def test_runtime_detection_and_missing_runtime_error(self) -> None:
        code, ov = self._req("GET", "/api/studio/overview", token=self.token)
        self.assertEqual(code, 200)
        assert isinstance(ov, dict)
        self.assertTrue(ov["ok"])
        self.assertIn("py", ov["runtimes"])
        self.assertIn("go", ov["runtimes"])
        self.assertIn("node", ov["runtimes"])
        self.assertTrue(ov["runtimes"]["py"]["available"])

        # 模拟缺失运行时：应给出友好错误且不崩溃
        missing_mgr = st.ScriptToolManager(self.tools_dir, runtime_overrides={"go": None, "node": None})
        res = missing_mgr.run_source(name="no_go", language="go", code="package main\nfunc main(){}", arguments={})
        self.assertFalse(res["ok"])
        self.assertIn("未检测到可用的 Go 运行时", res["stderr"])

    def test_python_script_full_lifecycle_hot_publish_to_mcp(self) -> None:
        code_v1 = (
            "import json, os, sys\n"
            "data = json.loads(sys.stdin.read() or '{}')\n"
            "args = data.get('arguments') or {}\n"
            "print(f\"py-v1:{os.environ.get('MCP_TOOL_NAME')}:{args.get('who', '')}\")\n"
        )
        status, created = self._req(
            "POST",
            "/api/studio/tools",
            {
                "name": "py_greet",
                "description": "Python 问候测试工具",
                "language": "py",
                "timeout": 10,
                "enabled": True,
                "inputSchema": {
                    "type": "object",
                    "properties": {"who": {"type": "string"}},
                    "required": ["who"],
                },
                "code": code_v1,
            },
            token=self.token,
        )
        self.assertEqual(status, 201, created)

        # 无需重启，标准 POST /mcp 立即发现并调用
        listed = self._mcp_rpc("tools/list", {})
        names = {t["name"] for t in listed["result"]["tools"]}
        self.assertIn("py_greet", names)

        called = self._mcp_rpc("tools/call", {"name": "py_greet", "arguments": {"who": "小智"}})
        self.assertFalse(called["result"]["isError"])
        self.assertEqual(called["result"]["content"][0]["text"], "py-v1:py_greet:小智")

        # 热更新源码 -> 立即生效
        code_v2 = (
            "import json, sys\n"
            "args = (json.loads(sys.stdin.read() or '{}').get('arguments') or {})\n"
            "print('py-v2:' + str(args.get('who', '')))\n"
        )
        status, _ = self._req(
            "PUT",
            "/api/studio/tools/py_greet",
            {"description": "更新后的工具", "language": "py", "timeout": 10, "enabled": True, "code": code_v2},
            token=self.token,
        )
        self.assertEqual(status, 200)
        called2 = self._mcp_rpc("tools/call", {"name": "py_greet", "arguments": {"who": "世界"}})
        self.assertEqual(called2["result"]["content"][0]["text"], "py-v2:世界")

        # 停用后从 tools/list 消失
        status, _ = self._req("POST", "/api/studio/tools/py_greet/toggle", {"enabled": False}, token=self.token)
        self.assertEqual(status, 200)
        listed2 = self._mcp_rpc("tools/list", {})
        self.assertNotIn("py_greet", {t["name"] for t in listed2["result"]["tools"]})

        # 删除并确认磁盘已清理
        status, _ = self._req("DELETE", "/api/studio/tools/py_greet", token=self.token)
        self.assertEqual(status, 200)
        self.assertFalse((self.tools_dir / "py_greet").exists())

    def test_node_script_e2e(self) -> None:
        runtimes = self.script_mgr.get_runtimes()
        if not runtimes["node"]["available"]:
            self.skipTest("本机未安装 Node.js")

        js_code = (
            "const fs = require('fs');\n"
            "const payload = JSON.parse(fs.readFileSync(0, 'utf8') || '{}');\n"
            "const a = Number((payload.arguments || {}).a || 0);\n"
            "const b = Number((payload.arguments || {}).b || 0);\n"
            "console.log(`node-sum:${a + b}`);\n"
        )
        status, _ = self._req(
            "POST",
            "/api/studio/tools",
            {
                "name": "node_calc",
                "description": "Node.js 加法测试",
                "language": "node",
                "timeout": 10,
                "enabled": True,
                "inputSchema": {
                    "type": "object",
                    "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
                },
                "code": js_code,
            },
            token=self.token,
        )
        self.assertEqual(status, 201)

        # 在线试运行
        status, run_res = self._req(
            "POST",
            "/api/studio/tools/run",
            {"name": "node_calc", "language": "node", "code": js_code, "arguments": {"a": 17, "b": 25}},
            token=self.token,
        )
        self.assertEqual(status, 200)
        assert isinstance(run_res, dict)
        self.assertTrue(run_res["ok"])
        self.assertEqual(run_res["stdout"].strip(), "node-sum:42")

        # 经由标准 MCP 调用
        called = self._mcp_rpc("tools/call", {"name": "node_calc", "arguments": {"a": 100, "b": 23}})
        self.assertFalse(called["result"]["isError"])
        self.assertEqual(called["result"]["content"][0]["text"], "node-sum:123")

    def test_go_script_build_cache_e2e_and_compile_error(self) -> None:
        runtimes = self.script_mgr.get_runtimes()
        if not runtimes["go"]["available"]:
            self.skipTest("本机未安装 Go")

        go_code = (
            "package main\n"
            "import (\n"
            '  "encoding/json"\n'
            '  "fmt"\n'
            '  "io"\n'
            '  "os"\n'
            ")\n"
            "func main() {\n"
            "  raw, _ := io.ReadAll(os.Stdin)\n"
            "  var p struct{ Arguments map[string]interface{} `json:\"arguments\"` }\n"
            "  _ = json.Unmarshal(raw, &p)\n"
            '  fmt.Printf("go-ok:%v\\n", p.Arguments["msg"])\n'
            "}\n"
        )
        status, _ = self._req(
            "POST",
            "/api/studio/tools",
            {
                "name": "go_echo",
                "description": "Go 回显测试",
                "language": "go",
                "timeout": 20,
                "enabled": True,
                "inputSchema": {"type": "object", "properties": {"msg": {"type": "string"}}},
                "code": go_code,
            },
            token=self.token,
        )
        self.assertEqual(status, 201)

        # 首次试运行：编译并缓存
        status, run1 = self._req(
            "POST",
            "/api/studio/tools/run",
            {"name": "go_echo", "language": "go", "code": go_code, "arguments": {"msg": "你好Go"}},
            token=self.token,
        )
        self.assertEqual(status, 200)
        assert isinstance(run1, dict)
        self.assertTrue(run1["ok"], run1)
        self.assertFalse(run1["compiled_cached"])
        self.assertEqual(run1["stdout"].strip(), "go-ok:你好Go")

        # 第二次试运行：命中 SHA-256 缓存，毫秒级执行
        status, run2 = self._req(
            "POST",
            "/api/studio/tools/run",
            {"name": "go_echo", "language": "go", "code": go_code, "arguments": {"msg": "缓存命中"}},
            token=self.token,
        )
        self.assertEqual(status, 200)
        assert isinstance(run2, dict)
        self.assertTrue(run2["ok"])
        self.assertTrue(run2["compiled_cached"])
        self.assertEqual(run2["stdout"].strip(), "go-ok:缓存命中")

        # 经标准 MCP 调用
        called = self._mcp_rpc("tools/call", {"name": "go_echo", "arguments": {"msg": "via-mcp"}})
        self.assertFalse(called["result"]["isError"])
        self.assertEqual(called["result"]["content"][0]["text"], "go-ok:via-mcp")

        # Go 编译错误清晰返回 stderr
        status, bad = self._req(
            "POST",
            "/api/studio/tools/run",
            {"name": "go_echo", "language": "go", "code": "package main\nfunc main(){ undefined_sym() }", "arguments": {}},
            token=self.token,
        )
        self.assertEqual(status, 200)
        assert isinstance(bad, dict)
        self.assertFalse(bad["ok"])
        self.assertIn("Go 编译失败", bad["stderr"])

        # 删除工具时自动清理缓存二进制
        status, _ = self._req("DELETE", "/api/studio/tools/go_echo", token=self.token)
        self.assertEqual(status, 200)
        leftovers = [f for f in self.script_mgr.cache_dir.iterdir() if f.name.startswith("go_echo_")]
        self.assertEqual(leftovers, [])

    def test_security_auth_traversal_conflict_and_timeout(self) -> None:
        # 1. 无 Token / 错误 Token -> 401
        code, _ = self._req("GET", "/api/studio/overview")
        self.assertEqual(code, 401)
        code, _ = self._req("POST", "/api/studio/tools/run", {"language": "py", "code": "print(1)"}, token="wrong")
        self.assertEqual(code, 401)

        # 2. 非法工具名 / 路径穿越 -> 400
        for bad_name in ["../evil", "..\\evil", "a/b", "123start", "bad name"]:
            code, _ = self._req(
                "POST",
                "/api/studio/tools",
                {"name": bad_name, "language": "py", "code": "print(1)"},
                token=self.token,
            )
            self.assertEqual(code, 400, f"应拦截非法名称: {bad_name}")

        code, _ = self._req("GET", "/api/studio/tools/%2e%2e", token=self.token)
        self.assertEqual(code, 400)

        # 3. 与内置工具重名 -> 409 Conflict
        code, _ = self._req(
            "POST",
            "/api/studio/tools",
            {"name": "shutdown_pc", "language": "py", "code": "print('hijack')"},
            token=self.token,
        )
        self.assertEqual(code, 409)

        # 4. 超时强制终止进程树
        status, timeout_res = self._req(
            "POST",
            "/api/studio/tools/run",
            {
                "name": "slow_test",
                "language": "py",
                "timeout": 1,
                "code": "import time\ntime.sleep(30)\nprint('never')\n",
                "arguments": {},
            },
            token=self.token,
        )
        self.assertEqual(status, 200)
        assert isinstance(timeout_res, dict)
        self.assertFalse(timeout_res["ok"])
        self.assertTrue(timeout_res["timed_out"])
        self.assertIn("超时", timeout_res["stderr"])

    def test_non_loopback_blocked_with_403(self) -> None:
        # 校验 is_loopback_ip 助手
        self.assertTrue(hub.is_loopback_ip("127.0.0.1"))
        self.assertTrue(hub.is_loopback_ip("::1"))
        self.assertTrue(hub.is_loopback_ip("::ffff:127.0.0.1"))
        self.assertFalse(hub.is_loopback_ip("192.168.1.50"))
        self.assertFalse(hub.is_loopback_ip("10.0.0.8"))
        self.assertFalse(hub.is_loopback_ip("8.8.8.8"))

        # 直接在 HTTP Handler 上模拟来自局域网其他设备 (192.168.1.50) 的请求，验证返回 403
        handler_cls = self.server.RequestHandlerClass
        for method, path in [
            ("GET", "/"),
            ("GET", "/api/studio/overview"),
            ("POST", "/api/studio/tools"),
            ("POST", "/api/studio/tools/run"),
        ]:
            raw_req = (
                f"{method} {path} HTTP/1.1\r\n"
                f"Host: 192.168.1.100:{self.port}\r\n"
                f"Authorization: Bearer {self.token}\r\n"
                f"Content-Length: 2\r\n\r\n{{}}"
            ).encode("utf-8")

            class FakeSocket:
                def __init__(self, data: bytes) -> None:
                    self._r = io.BytesIO(data)
                    self._w = io.BytesIO()

                def makefile(self, mode: str, *_args: object) -> io.BytesIO:
                    return self._r if "r" in mode else self._w

                def sendall(self, b: bytes) -> None:
                    self._w.write(b)

            sock = FakeSocket(raw_req)
            handler_cls(sock, ("192.168.1.50", 54321), self.server)
            resp_text = sock._w.getvalue().decode("utf-8", errors="replace")
            self.assertTrue(resp_text.startswith("HTTP/1.0 403") or resp_text.startswith("HTTP/1.1 403"), f"{method} {path} -> {resp_text[:120]}")


if __name__ == "__main__":
    unittest.main()
