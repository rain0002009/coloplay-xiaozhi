"""PC 关机代理服务的全链路安全测试（严格 --dry-run / mock，绝不真正执行关机）。"""

from __future__ import annotations

import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "pc_agent"))

import pc_power_agent as agent  # noqa: E402


class TestValidationHelpers(unittest.TestCase):
    def test_lan_and_loopback_ip_check(self) -> None:
        self.assertTrue(agent.is_lan_or_loopback_ip("127.0.0.1"))
        self.assertTrue(agent.is_lan_or_loopback_ip("::1"))
        self.assertTrue(agent.is_lan_or_loopback_ip("192.168.1.50"))
        self.assertTrue(agent.is_lan_or_loopback_ip("10.0.0.2"))
        self.assertTrue(agent.is_lan_or_loopback_ip("172.16.5.9"))
        self.assertTrue(agent.is_lan_or_loopback_ip("::ffff:192.168.1.50"))
        self.assertFalse(agent.is_lan_or_loopback_ip("8.8.8.8"))
        self.assertFalse(agent.is_lan_or_loopback_ip("1.1.1.1"))
        self.assertFalse(agent.is_lan_or_loopback_ip("not-an-ip"))

    def test_clamp_delay(self) -> None:
        self.assertEqual(agent.clamp_delay(None, 5), (5, None))
        self.assertEqual(agent.clamp_delay(0, 5), (0, None))
        self.assertEqual(agent.clamp_delay(300, 5), (300, None))
        self.assertEqual(agent.clamp_delay(12.0, 5), (12, None))
        self.assertIsNotNone(agent.clamp_delay(-1, 5)[1])
        self.assertIsNotNone(agent.clamp_delay(301, 5)[1])
        self.assertIsNotNone(agent.clamp_delay(True, 5)[1])
        self.assertIsNotNone(agent.clamp_delay("5", 5)[1])


class TestPowerControllerMockedRunner(unittest.TestCase):
    def test_mocked_windows_commands_never_execute_real_shutdown(self) -> None:
        executed: list[list[str]] = []

        def fake_runner(cmd: list[str]) -> tuple[int, str, str]:
            executed.append(list(cmd))
            if cmd[:2] == ["shutdown", "/a"] and len(executed) > 2:
                return 1116, "", "Unable to abort the system shutdown because no shutdown was in progress.(1116)"
            return 0, "", ""

        now = [100.0]
        ctrl = agent.PowerController(
            dry_run=False,
            default_delay=5,
            runner=fake_runner,
            clock=lambda: now[0],
        )

        # 仅在 Windows 或通过 mock platform 时测试非 dry-run 分支
        orig_system = agent.platform.system
        try:
            agent.platform.system = lambda: "Windows"  # type: ignore[assignment]
            code, resp = ctrl.schedule_shutdown(delay_seconds=10, force=True, reason="unit_test")
            self.assertEqual(code, 200)
            self.assertTrue(resp["ok"])
            self.assertEqual(executed[-1], ["shutdown", "/s", "/t", "10", "/f", "/c", "ColoPlay Xiaozhi: unit_test"])
            self.assertTrue(ctrl.status()["shutdown_scheduled"])

            code, resp = ctrl.cancel_shutdown()
            self.assertEqual(code, 200)
            self.assertTrue(resp["was_scheduled"])
            self.assertEqual(executed[-1], ["shutdown", "/a"])
            self.assertFalse(ctrl.status()["shutdown_scheduled"])

            # 再次取消：Windows 返回 1116 时仍返回 200 友好提示
            code, resp = ctrl.cancel_shutdown()
            self.assertEqual(code, 200)
            self.assertFalse(resp["was_scheduled"])
        finally:
            agent.platform.system = orig_system  # type: ignore[assignment]


class TestDryRunHttpServer(unittest.TestCase):
    def setUp(self) -> None:
        self.token = "test_secret_token_987654"
        self.controller = agent.PowerController(dry_run=True, default_delay=5)
        self.server = agent.create_server(
            host="127.0.0.1",
            port=0,
            token=self.token,
            controller=self.controller,
            lan_only=True,
        )
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def _request(
        self,
        method: str,
        path: str,
        body: dict | None = None,
        token: str | None = None,
    ) -> tuple[int, dict]:
        url = f"http://127.0.0.1:{self.port}{path}"
        headers = {"Accept": "application/json"}
        if token is not None:
            headers["X-Auth-Token"] = token
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_health_and_auth_guards(self) -> None:
        code, body = self._request("GET", "/health")
        self.assertEqual(code, 200)
        self.assertTrue(body["ok"])

        code, _ = self._request("GET", "/api/power/status")
        self.assertEqual(code, 401)

        code, _ = self._request("POST", "/api/power/shutdown", body={"delay_seconds": 5}, token="wrong-token")
        self.assertEqual(code, 401)

    def test_dry_run_shutdown_status_cancel_flow(self) -> None:
        code, st = self._request("GET", "/api/power/status", token=self.token)
        self.assertEqual(code, 200)
        self.assertTrue(st["dry_run"])
        self.assertFalse(st["shutdown_scheduled"])

        # 触发演练关机（默认 5 秒）
        code, res = self._request("POST", "/api/power/shutdown", body={}, token=self.token)
        self.assertEqual(code, 200)
        self.assertTrue(res["ok"])
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["delay_seconds"], 5)
        self.assertEqual(res["command"][:4], ["shutdown", "/s", "/t", "5"])

        # 状态应显示已安排倒计时
        code, st2 = self._request("GET", "/api/power/status", token=self.token)
        self.assertEqual(code, 200)
        self.assertTrue(st2["shutdown_scheduled"])
        self.assertGreaterEqual(st2["remaining_seconds"], 1)

        # 取消演练关机
        code, cancel_res = self._request("POST", "/api/power/cancel", body={}, token=self.token)
        self.assertEqual(code, 200)
        self.assertTrue(cancel_res["ok"])
        self.assertTrue(cancel_res["was_scheduled"])

        code, st3 = self._request("GET", "/api/power/status", token=self.token)
        self.assertEqual(code, 200)
        self.assertFalse(st3["shutdown_scheduled"])

    def test_reject_invalid_delay(self) -> None:
        code, res = self._request("POST", "/api/power/shutdown", body={"delay_seconds": 999}, token=self.token)
        self.assertEqual(code, 400)
        self.assertFalse(res["ok"])


if __name__ == "__main__":
    unittest.main()
