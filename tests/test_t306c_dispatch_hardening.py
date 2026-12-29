import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server


class _FakeHeaders(dict):
    def get_content_type(self):
        return self.get("Content-Type", "")

    def get_all(self, key):
        v = self.get(key)
        return [v] if v is not None else []


class _FakeHandler(server.Handler):
    def __init__(self, payload, method="POST", path="/api/outreach/dispatch-tick"):
        raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        self.path = path
        self.employee = None
        self.client_address = ("127.0.0.1", 12345)
        self.headers = _FakeHeaders({
            "Host": "127.0.0.1:8765",
            "Origin": "http://127.0.0.1:8765",
            "Content-Type": "application/json",
            "Content-Length": str(len(raw)),
        })
        self.rfile = io.BytesIO(raw)
        self.server = type("S", (), {"server_port": 8765})()
        self.responses = []

    def _send(self, code, payload, ctype="application/json; charset=utf-8"):
        self.responses.append((code, payload))


class DispatchHardeningTest(unittest.TestCase):
    def test_missing_db_returns_503_without_creating_empty_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            missing_db = os.path.join(tmp, "marketing.db")
            self.assertFalse(os.path.exists(missing_db))
            handler = _FakeHandler({"mode": "mock"})
            with mock.patch.object(server, "DATA_DIR", tmp):
                handler._handle("POST")
            self.assertFalse(os.path.exists(missing_db))
            self.assertEqual(handler.responses, [(503, {"error": "工作库暂不可用，请稍后重试"})])

    def test_client_disconnect_is_silent_and_unexpected_error_returns_500(self):
        h_disc = _FakeHandler({"mode": "mock"})
        with mock.patch.object(h_disc, "_outreach_dispatch_tick", side_effect=BrokenPipeError("closed")):
            h_disc._handle("POST")
        self.assertEqual(h_disc.responses, [])

        h_err = _FakeHandler({"mode": "mock"})
        with mock.patch.object(h_err, "_outreach_dispatch_tick", side_effect=RuntimeError("boom-secret")), \
             mock.patch.object(server, "log") as log_mock:
            h_err._handle("POST")
        self.assertEqual(h_err.responses, [(500, {"error": "邮件调度未完成，请刷新队列核对状态"})])
        self.assertNotIn("boom-secret", str(h_err.responses))
        log_mock.assert_called_once()


if __name__ == "__main__":
    unittest.main()
