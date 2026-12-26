"""三语言内置轻量 Runner / Helper（Python / Node.js / Go）+ 教程实战示例真执行全覆盖测试。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "pc_agent"))

import script_tools as st  # noqa: E402


def _extract_tutorial_examples_via_node() -> list[dict]:
    """用 Node.js 直接解析 pc_agent/studio/app.js 里的 TUTORIAL_EXAMPLES，保证测试与前端展示 100% 一致。"""
    app_js = (REPO_ROOT / "pc_agent" / "studio" / "app.js").read_text(encoding="utf-8")
    start = app_js.index("const TUTORIAL_EXAMPLES = [")
    end = app_js.index("\n  const state = {", start)
    snippet = app_js[start:end] + "\nconsole.log(JSON.stringify(TUTORIAL_EXAMPLES));\n"
    proc = subprocess.run(
        ["node", "-e", snippet],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=10,
        check=True,
    )
    return json.loads(proc.stdout)


def _start_local_webhook_server() -> tuple[ThreadingHTTPServer, int, threading.Thread]:
    class EchoHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:
            pass

        def do_GET(self) -> None:
            body = json.dumps({"method": "GET", "path": self.path, "ok": True}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(n).decode("utf-8", errors="replace")
            body = json.dumps({"method": "POST", "echo": json.loads(raw or "{}")}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), EchoHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port, t


class TestLightweightRunners(unittest.TestCase):
    def setUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.tools_dir = Path(self.tmpdir.name) / "custom_tools"
        self.mgr = st.ScriptToolManager(self.tools_dir, dry_run=True, default_delay=7)
        self.runtimes = self.mgr.get_runtimes()

    def tearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_python_runner_modes_types_ctx_helper_and_legacy(self) -> None:
        # 1. Starter 模板可直接运行
        r_tpl = self.mgr.run_source(
            name="py_tpl", language="py", code=st.STARTER_TEMPLATES["py"], arguments={"target": "小智"}
        )
        self.assertTrue(r_tpl["ok"], r_tpl)
        self.assertIn("你好，小智", r_tpl["stdout"])

        # 2. 单参 def run(args) 返回 dict -> 自动中文 JSON
        r_dict = self.mgr.run_source(
            name="py_dict",
            language="py",
            code="def run(args):\n    return {'问候': args.get('k'), 'num': 42, 'ok': True}\n",
            arguments={"k": "世界"},
        )
        self.assertTrue(r_dict["ok"], r_dict)
        self.assertEqual(json.loads(r_dict["stdout"]), {"问候": "世界", "num": 42, "ok": True})

        # 3. 双参 def run(args, ctx) + 返回 list / int / bool / None
        r_ctx = self.mgr.run_source(
            name="py_ctx",
            language="py",
            code=(
                "def run(args, ctx):\n"
                "    return {'tool': ctx.tool, 'dry': ctx.dry_run, 'delay': ctx.default_delay, 'has_cache': bool(ctx.cache_dir)}\n"
            ),
            arguments={},
        )
        self.assertTrue(r_ctx["ok"], r_ctx)
        self.assertEqual(
            json.loads(r_ctx["stdout"]),
            {"tool": "py_ctx", "dry": True, "delay": 7, "has_cache": True},
        )

        # 4. async def run(args, ctx) 支持
        r_async = self.mgr.run_source(
            name="py_async",
            language="py",
            code="async def run(args):\n    return args.get('x', 0) * 3\n",
            arguments={"x": 14},
        )
        self.assertTrue(r_async["ok"], r_async)
        self.assertEqual(r_async["stdout"].strip(), "42")

        # 5. import mcp_helper 直接使用 ok / arg / is_dry_run / fail
        r_helper = self.mgr.run_source(
            name="py_helper",
            language="py",
            code=(
                "import mcp_helper as mcp\n"
                "mcp.ok(f\"{mcp.arg('who', 'guest')}|dry={mcp.is_dry_run()}|delay={mcp.default_delay()}\")\n"
            ),
            arguments={"who": "colo"},
        )
        self.assertTrue(r_helper["ok"], r_helper)
        self.assertEqual(r_helper["stdout"].strip(), "colo|dry=True|delay=7")

        # 6. 抛异常自动转非 0 退出码与清晰错误信息
        r_err = self.mgr.run_source(
            name="py_err",
            language="py",
            code="def run(args):\n    raise ValueError('参数非法测试')\n",
            arguments={},
        )
        self.assertFalse(r_err["ok"])
        self.assertNotEqual(r_err["exit_code"], 0)
        self.assertIn("参数非法测试", r_err["stderr"])

        # 7. 100% 向后兼容传统 stdin -> stdout 完整脚本
        legacy_py = (
            "import json, sys\n"
            "if __name__ == '__main__':\n"
            "    p = json.loads(sys.stdin.read())\n"
            "    print('legacy-py:' + p['tool'] + ':' + p['arguments']['v'])\n"
        )
        r_leg = self.mgr.run_source(name="py_leg", language="py", code=legacy_py, arguments={"v": "ok"})
        self.assertTrue(r_leg["ok"], r_leg)
        self.assertEqual(r_leg["stdout"].strip(), "legacy-py:py_leg:ok")

    def test_node_runner_cjs_esm_async_helper_and_legacy(self) -> None:
        if not self.runtimes["node"]["available"]:
            self.skipTest("本机未安装 Node.js")

        # 1. Starter 模板
        r_tpl = self.mgr.run_source(
            name="node_tpl", language="node", code=st.STARTER_TEMPLATES["node"], arguments={"target": "小智"}
        )
        self.assertTrue(r_tpl["ok"], r_tpl)
        self.assertIn("你好，小智", r_tpl["stdout"])

        # 2. CJS async module.exports 返回对象 + 读取 ctx
        r_cjs = self.mgr.run_source(
            name="node_cjs",
            language="node",
            code="module.exports = async (args, ctx) => ({ tool: ctx.tool, dry: ctx.dryRun, delay: ctx.defaultDelay, v: args.v });\n",
            arguments={"v": "hello"},
        )
        self.assertTrue(r_cjs["ok"], r_cjs)
        self.assertEqual(
            json.loads(r_cjs["stdout"]),
            {"tool": "node_cjs", "dry": True, "delay": 7, "v": "hello"},
        )

        # 3. exports.run 写法
        r_exp = self.mgr.run_source(
            name="node_exp",
            language="node",
            code="exports.run = (args) => `exp:${args.n * 2}`;\n",
            arguments={"n": 21},
        )
        self.assertTrue(r_exp["ok"], r_exp)
        self.assertEqual(r_exp["stdout"].strip(), "exp:42")

        # 4. ESM export default async function run(args, ctx)
        r_esm = self.mgr.run_source(
            name="node_esm",
            language="node",
            code="export default async function run(args, ctx) { return `esm:${ctx.tool}:${args.msg}`; }\n",
            arguments={"msg": "ok"},
        )
        self.assertTrue(r_esm["ok"], r_esm)
        self.assertEqual(r_esm["stdout"].strip(), "esm:node_esm:ok")

        # 5. require("mcp_helper") & globalThis.mcp
        r_hlp = self.mgr.run_source(
            name="node_hlp",
            language="node",
            code='const h = require("mcp_helper"); h.ok(`${h.arg("k")}|${mcp.dryRun}|${mcp.defaultDelay}`);\n',
            arguments={"k": "abc"},
        )
        self.assertTrue(r_hlp["ok"], r_hlp)
        self.assertEqual(r_hlp["stdout"].strip(), "abc|true|7")

        # 6. 抛错转非 0 退出码
        r_err = self.mgr.run_source(
            name="node_err",
            language="node",
            code='module.exports = async () => { throw new Error("Node错误测试"); };\n',
            arguments={},
        )
        self.assertFalse(r_err["ok"])
        self.assertIn("Node错误测试", r_err["stderr"])

        # 7. 100% 向后兼容传统 fs.readFileSync(0) 脚本
        legacy_js = (
            'const fs = require("fs");\n'
            'const p = JSON.parse(fs.readFileSync(0, "utf8"));\n'
            'console.log("legacy-node:" + p.tool + ":" + p.arguments.v);\n'
        )
        r_leg = self.mgr.run_source(name="node_leg", language="node", code=legacy_js, arguments={"v": "kept"})
        self.assertTrue(r_leg["ok"], r_leg)
        self.assertEqual(r_leg["stdout"].strip(), "legacy-node:node_leg:kept")

    def test_go_runner_modes_args_methods_cache_and_legacy(self) -> None:
        if not self.runtimes["go"]["available"]:
            self.skipTest("本机未安装 Go")

        # 1. Starter 模板 + 二次命中 SHA-256 缓存
        r1 = self.mgr.run_source(
            name="go_tpl", language="go", code=st.STARTER_TEMPLATES["go"], arguments={"target": "小智"}, timeout=30
        )
        self.assertTrue(r1["ok"], r1)
        self.assertFalse(r1["compiled_cached"])
        self.assertIn("你好，小智", r1["stdout"])

        r2 = self.mgr.run_source(
            name="go_tpl", language="go", code=st.STARTER_TEMPLATES["go"], arguments={"target": "缓存"}, timeout=30
        )
        self.assertTrue(r2["ok"], r2)
        self.assertTrue(r2["compiled_cached"])
        self.assertIn("你好，缓存", r2["stdout"])

        # 2. 单参 Run(args Args) + Args 全部类型方法 + Bind + 返回 map 自动 JSON
        go_methods = (
            "package main\n"
            "type Req struct { Tag string `json:\"tag\"` }\n"
            "func Run(args Args) (any, error) {\n"
            "  var req Req\n"
            "  if err := args.Bind(&req); err != nil { return nil, err }\n"
            "  return map[string]any{\n"
            '    "s": args.String("s", "d"),\n'
            '    "i": args.Int("i", 0),\n'
            '    "f": args.Float("f", 0),\n'
            '    "b": args.Bool("b", false),\n'
            '    "tag": req.Tag,\n'
            '    "dry": MCP.DryRun,\n'
            '    "delay": MCP.DefaultDelay,\n'
            "  }, nil\n"
            "}\n"
        )
        r_m = self.mgr.run_source(
            name="go_methods",
            language="go",
            code=go_methods,
            arguments={"s": "中文", "i": 9, "f": 2.5, "b": True, "tag": "ok"},
            timeout=30,
        )
        self.assertTrue(r_m["ok"], r_m)
        self.assertEqual(
            json.loads(r_m["stdout"]),
            {"s": "中文", "i": 9, "f": 2.5, "b": True, "tag": "ok", "dry": True, "delay": 7},
        )

        # 3. 返回 error 自动转非 0 退出码
        r_err = self.mgr.run_source(
            name="go_err",
            language="go",
            code='package main\nimport "errors"\nfunc Run(args Args) (any, error) { return nil, errors.New("Go业务失败") }\n',
            arguments={},
            timeout=30,
        )
        self.assertFalse(r_err["ok"])
        self.assertIn("Go业务失败", r_err["stderr"])

        # 4. 100% 向后兼容传统自带 func main() 的完整 Go 脚本
        legacy_go = (
            "package main\n"
            'import ("encoding/json"; "fmt"; "io"; "os")\n'
            "func main() {\n"
            "  raw, _ := io.ReadAll(os.Stdin)\n"
            "  var p struct{ Tool string; Arguments map[string]any }\n"
            "  _ = json.Unmarshal(raw, &p)\n"
            '  fmt.Printf("legacy-go:%s:%v\\n", p.Tool, p.Arguments["k"])\n'
            "}\n"
        )
        r_leg = self.mgr.run_source(name="go_leg", language="go", code=legacy_go, arguments={"k": "ok"}, timeout=30)
        self.assertTrue(r_leg["ok"], r_leg)
        self.assertEqual(r_leg["stdout"].strip(), "legacy-go:go_leg:ok")

    def test_all_tutorial_examples_execute_cleanly_in_py_go_node(self) -> None:
        """真实抽取并运行教程页里的全部 3x3=9 段实战示例代码，确保零语法/运行错误。"""
        if not self.runtimes["node"]["available"]:
            self.skipTest("需要 Node.js 解析 app.js 示例")

        examples = _extract_tutorial_examples_via_node()
        self.assertEqual([e["id"] for e in examples], ["calc_bmi", "pc_system_info", "call_http_webhook"])

        srv, port, thread = _start_local_webhook_server()
        try:
            test_args_map = {
                "calc_bmi": {"height_cm": 175, "weight_kg": 68},
                "pc_system_info": {"drive": "C:"},
                "call_http_webhook": {"url": f"http://127.0.0.1:{port}/hook", "method": "POST", "message": "你好小智"},
            }
            expected_substr = {
                "calc_bmi": "BMI 为 22.2",
                "pc_system_info": "核 CPU",
                "call_http_webhook": "请求成功（HTTP 200）",
            }

            for ex in examples:
                ex_id = ex["id"]
                for lang in ("py", "node", "go"):
                    if not self.runtimes[lang]["available"]:
                        continue
                    code = ex["codes"][lang]
                    res = self.mgr.run_source(
                        name=f"tut_{ex_id}_{lang}",
                        language=lang,
                        code=code,
                        arguments=test_args_map[ex_id],
                        timeout=30,
                    )
                    self.assertTrue(res["ok"], f"教程示例失败 {ex_id}/{lang}: {res}")
                    self.assertIn(
                        expected_substr[ex_id],
                        res["stdout"],
                        f"教程示例输出不符合预期 {ex_id}/{lang}: {res['stdout']}",
                    )
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
