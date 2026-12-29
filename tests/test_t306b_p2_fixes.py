"""T306B · 合成客户、临时工作库和模拟发送。"""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection, HTTPResponse
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import core
import outreach_mail as mail
import server


class OutreachFixes(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.conn = core.connect(self.root / "marketing.db")
        self.addCleanup(self.conn.close)
        self.cid = mail.import_dot_leads(self.conn, [
            dict(name="North Loom", email="buyer@north.test", region="US", comm_language="PT")
        ])["company_ids"][0]

    def queue(self):
        sid = mail.create_outreach_sequence(self.conn, self.cid, language="EN", base_utc="2001-01-01")
        for q in mail.list_sequences(self.conn)[0]["rounds"]:
            core.set_draft_status(self.conn, q["draft_id"], "可使用", "Reviewer")
        mail.approve_and_queue_sequence(self.conn, sid, "Reviewer")
        return sid

    def statuses(self):
        return [r[0] for r in self.conn.execute("SELECT status FROM email_dispatch_queue ORDER BY round_no")]

    def test_slow_smtp_dispatch_does_not_block_concurrent_reads(self):
        try:
            httpd = server.Server(("127.0.0.1", 0), server.Handler)
            self.addCleanup(httpd.server_close)
            probe = HTTPConnection(*httpd.server_address, timeout=2)
            probe.connect()
            probe.close()
        except OSError as exc:
            if getattr(exc, "winerror", None) == 10013:
                # 沙箱禁止回环时，宿主机必须补跑此用例。
                self.skipTest("回环受限，宿主机必跑")
            raise
        thread = threading.Thread(target=httpd.serve_forever, args=(0.05,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(httpd.shutdown)

        def request(path, body):
            client = HTTPConnection(*httpd.server_address, timeout=4)
            try:
                client.request("POST" if body else "GET", "/api/" + path, body,
                               {"Origin": f"http://127.0.0.1:{httpd.server_port}", "Content-Type": "application/json"})
                response = client.getresponse()
                return response.status, json.loads(response.read())
            finally:
                client.close()

        self.check_concurrent_reads(request)

    def request(self, path, body, origin="http://127.0.0.1:8765", mime="application/json", length=None):
        raw = (f"{'POST' if body else 'GET'} /api/{path} HTTP/1.0\r\nHost: 127.0.0.1:8765\r\n"
               f"Origin: {origin}\r\nContent-Type: {mime}\r\n"
               f"Content-Length: {len(body.encode()) if length is None else length}\r\n\r\n{body}").encode()
        output = BytesIO()
        sock = SimpleNamespace(makefile=lambda *args: BytesIO(raw), sendall=output.write)
        server.Handler(sock, ("127.0.0.1", 1234), SimpleNamespace(server_port=8765))
        output.seek(0)
        response = HTTPResponse(SimpleNamespace(makefile=lambda *args: output))
        response.begin()
        return response.status, json.loads(response.read())

    def test_concurrent_reads_in_memory_http(self):
        self.check_concurrent_reads(self.request)

    def test_dispatch_guards(self):
        path = "outreach/dispatch-tick"
        with patch.object(server, "DATA_DIR", self.root):
            self.assertEqual(self.request(path, "{}", origin="http://other.test")[0], 403)
            self.assertEqual(self.request(path, "{}", mime="text/plain")[0], 415)
            for body in ("[", "[]", '{"mode":"smtp"}', '{"max_send":-1}', " " * 513):
                self.assertEqual(self.request(path, body)[0], 400)
            self.assertEqual(self.request(path, "{}", length=3)[0], 400)
            mail.save_smtp_config(self.conn, dict(mode="smtp", host="smtp.sender.test", sender_email="a@sender.test"))
            with patch.object(server.Handler, "employee", "Employee"):
                self.assertEqual(self.request(path, '{"mode":"smtp"}')[0], 403)
        with patch.object(server, "DATA_DIR", self.root / "missing"):
            self.assertEqual(self.request(path, "{}"), (503, {"error": "工作库暂不可用，请稍后重试"}))

    def test_mode_change_before_dispatch(self):
        self.queue()
        cfg = mail.get_smtp_config(self.conn)
        with patch.object(mail, "get_smtp_config", side_effect=[cfg] + [dict(cfg, mode="smtp")] * 3):
            with self.assertRaises(core.UserError):
                server.outreach_route(self.conn, "POST", "dispatch-tick", {"mode": "mock"}, "Employee")
        self.assertEqual(self.statuses(), ["approved_queued"] * 3)

    def test_unsubscribe_during_failed_send(self):
        sid = self.queue()
        other = sqlite3.connect(self.root / "marketing.db")
        self.addCleanup(other.close)
        other.row_factory = sqlite3.Row

        def fail(message):
            mail.record_email_event(other, sid, "unsubscribed")
            raise core.UserError("模拟配置错误")

        with self.assertRaisesRegex(core.UserError, "模拟配置错误"):
            mail.run_dispatch_tick(self.conn, transport=SimpleNamespace(send=fail))
        self.assertEqual(self.statuses(), ["cancelled"] * 3)

    def check_concurrent_reads(self, request):
        self.queue()
        started = threading.Event()
        smtp = mail.MockSmtpTransport()
        send = smtp.send

        def slow_send(message):
            started.set()
            time.sleep(0.8)
            return send(message)

        smtp.send = slow_send

        def checked(path, body=""):
            start = time.monotonic()
            status, data = request(path, body)
            self.assertEqual(status, 200, data)
            if not body:
                self.assertLess(time.monotonic() - start, 0.3, path)
            return data

        with patch.multiple(server, DATA_DIR=self.root, CONN=self.conn, OUTREACH_TRANSPORT=smtp,
                            LAST_BACKUP_DAY=core.now()[:10]), ThreadPoolExecutor(3) as pool:
            tick = pool.submit(checked, "outreach/dispatch-tick", '{"mode":"mock"}')
            if not started.wait(2):
                self.fail(f"未进入模拟发送，调度返回 {tick.result()}")
            reads = [pool.submit(checked, path) for path in ("companies", "outreach/overview")]
            for read in reads:
                read.result()
            self.assertEqual(self.statuses()[0], "sending")
            self.assertEqual(tick.result()["sent"], 1)
        self.assertEqual(self.statuses(), ["sent_accepted", "approved_queued", "approved_queued"])

    def test_db_lock_released_during_send(self):
        self.queue()
        lock, started, resume = threading.Lock(), threading.Event(), threading.Event()
        smtp = mail.MockSmtpTransport()
        writes = []
        self.conn.set_trace_callback(lambda sql: writes.append(lock.locked()) if sql.startswith("UPDATE ") else None)

        def send(message):
            started.set()
            self.assertTrue(resume.wait(2))
            return {"accepted": True}

        smtp.send = send
        with ThreadPoolExecutor(1) as pool:
            tick = pool.submit(mail.run_dispatch_tick, self.conn, transport=smtp, db_lock=lock)
            try:
                if not started.wait(2):
                    self.fail(f"未进入模拟发送，调度返回 {tick.result()}")
                self.assertTrue(lock.acquire(timeout=0.3))
                try:
                    self.assertEqual(self.statuses()[0], "sending")
                finally:
                    lock.release()
            finally:
                resume.set()
            self.assertEqual(tick.result()["sent"], 1)
        self.assertGreaterEqual(len(writes), 2)
        self.assertTrue(all(writes))

    def test_unknown_profile_language_falls_back_to_en_explicit_raises(self):
        for language in (None, "", "   "):
            mail.create_outreach_sequence(self.conn, self.cid, language=language)
            self.assertEqual(mail.list_sequences(self.conn)[0]["language"], "EN")
        with self.assertRaisesRegex(core.UserError, "请选择支持的沟通语言"):
            mail.create_outreach_sequence(self.conn, self.cid, language="PT")

    def test_cross_company_check_ignores_fixed_closing_still_catches_body(self):
        mail.import_dot_leads(self.conn, [dict(name="Best", email="a@best.test")])
        mail.create_outreach_sequence(self.conn, self.cid, language="EN")
        q = mail.list_sequences(self.conn)[0]["rounds"][0]
        self.assertIn("Best regards,", q["draft"]["body"])
        self.assertEqual(q["issues"], [])
        with self.conn:
            self.conn.execute("UPDATE drafts SET body=? WHERE id=?", ("Dear Best,\n" + q["draft"]["body"], q["draft_id"]))
        self.assertIn("出现其他公司名称", mail.list_sequences(self.conn)[0]["rounds"][0]["issues"])

    def test_signature_exemption_is_limited_to_company_names(self):
        mail.import_dot_leads(self.conn, [dict(name="Sender", email="a@sender.test")])
        core.set_setting(self.conn, "sig_company", "Sender")
        core.set_setting(self.conn, "sig_name", "[姓名] 127.0.0.1 USD 25")
        for lang in mail.OUTREACH_LANGUAGES:
            mail.create_outreach_sequence(self.conn, self.cid, language=lang)
        for seq in mail.list_sequences(self.conn):
            issues = seq["rounds"][0]["issues"]
            self.assertNotIn("出现其他公司名称", issues)
            self.assertIn("仍有未替换占位符", issues)
            self.assertIn("含禁发词或内部地址", issues)
            self.assertIn("价格", issues)

    def test_all_rounds_sent_still_allows_delayed_reply_and_unsubscribe(self):
        sid = self.queue()
        for day in ("2001-01-02", "2001-01-10", "2001-01-20"):
            self.assertEqual(mail.run_dispatch_tick(self.conn, day)["sent"], 1)
        self.assertEqual(self.statuses(), ["sent_accepted"] * 3)
        self.assertEqual(mail.list_sequences(self.conn)[0]["status"], "approved_queued")
        self.conn.execute("CREATE TRIGGER fail_reply BEFORE INSERT ON tasks BEGIN SELECT RAISE(ABORT, 'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            mail.record_email_event(self.conn, sid, "replied")
        self.assertEqual(mail.list_sequences(self.conn)[0]["status"], "approved_queued")
        self.assertIsNone(self.conn.execute("SELECT id FROM email_events WHERE event_type='replied'").fetchone())
        self.conn.execute("DROP TRIGGER fail_reply")
        for event in ("replied", "unsubscribed"):
            mail.record_email_event(self.conn, sid, event)
            self.assertEqual(mail.list_sequences(self.conn)[0]["status"], "stopped_" + event)
            self.assertEqual(self.statuses(), ["sent_accepted"] * 3)
        self.assertEqual([t["action"] for t in core.task_list(self.conn)], ["处理客户回复"])
        self.assertEqual(core.people_of(self.conn, self.cid)[0]["stopped"], 1)
