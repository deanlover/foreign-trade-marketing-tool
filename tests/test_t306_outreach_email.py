"""T306 · 仅使用临时库、合成资料和内存中的 HTTP 请求。"""
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core
import outreach_mail as mail
import server

BASE = "2026-03-06T12:00:00+00:00"  # 周五，美东夏令时开始前
FIRST = "2026-03-06T14:30:00+00:00"
SECOND = "2026-03-10T13:30:00+00:00"


class Outreach(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.db = self.root / "marketing.db"
        self.c = sqlite3.connect(self.db)
        self.addCleanup(self.c.close)
        self.c.row_factory = sqlite3.Row
        self.c.execute("PRAGMA foreign_keys=ON")
        self.c.execute("PRAGMA synchronous=OFF")  # 仅临时测试库，避免逐表同步刷盘。
        core._migrate(self.c)
        self.smtp = mail.MockSmtpTransport()

    def lead(self, name="North Loom", email="buyer@north.test", **fields):
        data = dict(company_name=name, email=email, region="US", product_lines="K-PO", **fields)
        return mail.import_dot_leads(self.c, [data])["company_ids"][0]

    def sequence(self, cid=None, **kwargs):
        return mail.create_outreach_sequence(self.c, cid or self.lead(), base_utc=BASE, **kwargs)

    def rounds(self, sid):
        return next(s for s in mail.list_sequences(self.c) if s["id"] == sid)["rounds"]

    def approve(self, sid):
        for q in self.rounds(sid):
            core.set_draft_status(self.c, q["draft_id"], "可使用", "Reviewer")
        mail.approve_and_queue_sequence(self.c, sid, "Reviewer")

    def tick(self, at=FIRST):
        return mail.run_dispatch_tick(self.c, at, self.smtp)

    def test_incremental_upgrade(self):
        path = self.root / "old.db"
        old = sqlite3.connect(path)
        old.executescript("CREATE TABLE companies(id INTEGER PRIMARY KEY,name TEXT,status TEXT);"
                          "INSERT INTO companies VALUES(42,'Old','不适合/停止联系');")
        old.close()
        for _ in range(2):
            conn = core.connect(path)
            self.addCleanup(conn.close)
            row = core.one(conn, "SELECT * FROM companies WHERE id=42")
            self.assertEqual((row["status"], row["name"]), (core.STOPPED, "Old"))
            self.assertTrue(all(row[k] is None for k in ("dot_lead_id", "timezone_hint", "email_grade",
                                                        "product_lines", "comm_language", "evidence_summary")))
            self.assertEqual(mail.overview(conn)["sequences"], 0)
            conn.close()

    def test_dot_csv_json_and_batch(self):
        csv_path = self.root / "list.csv"
        csv_path.write_text("线索ID,公司名称,官网,地区,采购商类型,邮箱,邮箱等级,产品线,沟通语言,来源,核查日期,匹配依据,证据摘要,联系人,岗位\n"
                            "L1,Oak Mill,https://www.oak.test,德国,品牌商,Buyer@eu.oak.co.uk,A,K-CA,DE,官网,2026-01-01,针织,,Anna,Buyer\n"
                            "L2,Oak Trading,,,品牌商,x@oak.co.uk,,,,,,,,,\n"
                            "L3,oak  mill,,,品牌商,y@other.test,,,,,,,,,\n", encoding="utf-8-sig")
        with patch.dict(os.environ, {"ZQ_DOT_IMPORT_ROOT": str(self.root)}):
            stats = mail.import_dot_leads(self.c, file_path=csv_path.name, batch_code="Lot1")
        self.assertEqual((stats["total"], stats["inserted"], stats["skipped_batch_domain_duplicate"]), (3, 1, 2))
        record = dict(company_name="Oak Retail", website="https://oak.test/a", email="buyer@eu.oak.co.uk",
                      email_grade="B", evidence_summary="catalog", language="EN", lead_id="L4")
        file = self.root / "extra.json"
        file.write_text(json.dumps([record]), encoding="utf8")
        self.assertEqual(mail.import_dot_leads(self.c, [record], batch_code="Lot1")["skipped_batch_domain_duplicate"], 1)
        self.assertEqual(mail.import_dot_leads(self.c, file_path=file, allowed_root=self.root)["enriched"], 1)
        self.assertEqual(mail.import_dot_leads(self.c, [record])["skipped_duplicate"], 1)
        c = core.one(self.c, "SELECT * FROM companies")
        self.assertEqual([c[k] for k in ("name", "email_grade", "dot_lead_id", "evidence_summary", "comm_language")],
                         ["Oak Mill", "A", "L1", "catalog", "DE"])
        self.assertEqual([(p["name"], p["title"]) for p in core.people_of(self.c, c["id"])], [("Anna", "Buyer")])
        core.save_company(self.c, {"status": core.STOPPED}, c["id"])
        self.assertEqual(mail.import_dot_leads(self.c, [record])["skipped_stopped"], 1)
        self.assertTrue(core.company_stopped(self.c, c["id"]))
        self.assertEqual(len(mail.import_dot_leads(self.c, [{}, None])["errors"]), 2)

    def test_path_boundary(self):
        allowed = self.root / "in"
        allowed.mkdir()
        outside = self.root / "other.csv"
        outside.write_text("company_name,email", encoding="utf8")
        link = allowed / "alias.csv"
        os.link(outside, link)
        for path in [allowed / ".." / outside.name, outside, allowed, link, allowed / "missing.csv"]:
            with self.subTest(path=path), self.assertRaises(core.UserError):
                mail.resolve_safe_import_path(path, allowed)

    def test_verified_cards_sources_and_languages(self):
        core.save_product(self.c, dict(name="Unverified", category="儿童", material="unknown"))
        core.save_product(self.c, dict(name="Adult", category="成人", sizes="XL", sizes_status="已核实"))
        pid = core.save_product(self.c, dict(name="Junior", category="儿童", material="cotton", material_status="已核实",
                    lead_time="never-promise", moq="unknown", site_url="https://site.test/k", ali_url="https://ali.test/k"))
        self.assertEqual(mail.match_verified_products(self.c, "K-CA", 1)[0]["id"], pid)
        core.set_setting(self.c, "sig_name", "Sample Team")
        core.set_setting(self.c, "sig_contact", "office@sender.test")
        for i, lang in enumerate(mail.OUTREACH_LANGUAGES):
            cid = self.lead("Buyer Group %d" % i, f"client@domain{i}.test", language=lang,
                            source="阿里国际站" if i % 2 else "独立站")
            items = self.rounds(self.sequence(cid))
            self.assertEqual([q["round_no"] for q in items], [1, 2, 3])
            self.assertEqual(len({q["idempotency_key"] for q in items}), 3)
            self.assertEqual(len({q["draft"]["body"] for q in items}), 3)
            for q in items:
                draft = q["draft"]
                self.assertEqual((draft["language"], draft["kind"], draft["status"]), (lang, "开发信", "待审"))
                self.assertEqual(q["issues"], [])
                for text in ("cotton", "Junior", "Sample Team", "Buyer Group %d" % i, "ali.test" if i % 2 else "site.test"):
                    self.assertIn(text, draft["body"])
                for text in ("unknown", "never-promise", "Unverified", "site.test" if i % 2 else "ali.test"):
                    self.assertNotIn(text, draft["body"])

    def test_windows(self):
        for region, expected in [("US", FIRST), ("英国", "2026-03-09T09:30:00+00:00"),
                                 ("DE", "2026-03-09T08:30:00+00:00"), ("Asia/Tokyo", "2026-03-09T00:30:00+00:00"),
                                 ("澳大利亚", "2026-03-08T22:30:00+00:00")]:
            with self.subTest(region=region):
                when, label, tz = mail.compute_local_send_window(region, BASE)
                self.assertEqual(when, expected)
                self.assertIn("09:30 " + tz, label)
        self.assertEqual(mail.compute_local_send_window("美国", BASE, 4)[0], SECOND)
        self.assertEqual(mail.compute_local_send_window("法国", "2026-07-04")[0], "2026-07-06T07:30:00+00:00")
        self.assertEqual([q["scheduled_at_utc"] for q in self.rounds(self.sequence())],
                         [FIRST, SECOND, "2026-03-16T13:30:00+00:00"])

    def test_all_rounds_must_pass(self):
        sid = self.sequence(self.lead("One"))
        self.lead("OneWorld", "hello@other.test")
        with self.assertRaisesRegex(core.UserError, "未审核"):
            mail.approve_and_queue_sequence(self.c, sid, "review")
        items = self.rounds(sid)
        for q in items:
            core.set_draft_status(self.c, q["draft_id"], "可使用")
        for text in ("[待补]", "{{company}}", "[姓名]", "[业务员1]", "[公司名称/联系方式 待补]",
                     "Cygnet Living", "Designed in USA", "Western Union", "192.168.1.1", "127.0.0.1",
                     "成本", "工厂联系", "OneWorld", "USD 25"):
            with self.subTest(text=text):
                self.c.execute("UPDATE drafts SET body=? WHERE id=?", ("Hello " + text + " unsubscribe", items[2]["draft_id"]))
                self.c.commit()
                with self.assertRaisesRegex(core.UserError, "第3轮"):
                    mail.approve_and_queue_sequence(self.c, sid, "review")
        self.c.execute("UPDATE drafts SET body='Hello',subject='',recipient_text='bad'")
        self.c.commit()
        with self.assertRaisesRegex(core.UserError, "退订"):
            mail.approve_and_queue_sequence(self.c, sid, "review")
        self.assertTrue(all(q["status"] == "draft" for q in self.rounds(sid)))

    def test_stop_and_blacklist_at_each_gate(self):
        cid = self.lead()
        sid = self.sequence(cid)
        for kind, value in [("邮箱", "buyer@north.test"), ("域名", "north.test"), ("国家/地区", "美国")]:
            bid = core.add_black(self.c, dict(kind=kind, value=value))
            with self.assertRaisesRegex(core.UserError, "黑名单"):
                self.sequence(cid)
            with self.assertRaisesRegex(core.UserError, "黑名单"):
                self.approve(sid)
            core.remove_black(self.c, bid)
        self.approve(sid)
        core.save_company(self.c, {"status": core.STOPPED}, cid)
        with self.assertRaises(core.UserError):
            self.sequence(cid)
        self.assertEqual(self.tick()["cancelled"], 1)
        self.assertTrue(all(q["status"] == "cancelled" for q in self.rounds(sid)))
        self.assertFalse(self.smtp.sent)

    def test_product_withdrawal_after_approval(self):
        pid = core.save_product(self.c, dict(name="Card", material="cotton", material_status="已核实"))
        sid = self.sequence()
        self.approve(sid)
        core.save_product(self.c, {"material_status": "待核实"}, pid)
        self.assertEqual(self.tick()["cancelled"], 1)
        self.assertFalse(self.smtp.sent)

    def test_idempotent_limit_cooldown_and_contact(self):
        mail.save_smtp_config(self.c, {"daily_limit": 1})
        for name, address in [("North", "a@north.test"), ("South", "b@south.test"), ("Annex", "c@uk.north.test")]:
            self.approve(self.sequence(self.lead(name, address)))
        self.assertEqual(self.tick(BASE)["sent"], 0)
        self.assertEqual(self.tick()["sent"], 1)
        self.assertEqual(self.tick()["sent"], 0)
        self.assertEqual(mail.overview(self.c)["queued"], 8)
        self.assertEqual(self.tick("2026-03-07")["sent"], 1)
        mail.save_smtp_config(self.c, {"daily_limit": 10})
        self.assertEqual(self.tick("2026-03-08")["sent"], 0)
        self.assertEqual(self.tick(SECOND)["sent"], 1)
        self.assertEqual(self.tick("2026-03-11T13:30:00Z")["sent"], 1)
        self.assertEqual(len(self.smtp.sent), 4)
        logs = core.rows(self.c.execute("SELECT * FROM contact_logs ORDER BY id"))
        self.assertEqual(logs[0]["channel"], "营销邮件(模拟)")
        self.assertEqual(logs[0]["result"], "发送服务已接受(Round 1)")
        self.assertEqual(logs[-1]["result"], "发送服务已接受(Round 2)")

    def test_late_tick_does_not_send_all_rounds(self):
        self.approve(self.sequence())
        self.assertEqual([self.tick("2026-04-01")["sent"] for _ in range(3)], [1, 0, 0])

    def test_second_connection_sees_committed_claim(self):
        sid = self.sequence()
        self.approve(sid)
        other = sqlite3.connect(self.db)
        self.addCleanup(other.close)
        other.row_factory = sqlite3.Row
        send = self.smtp.send

        def sending(message):
            state = other.execute("SELECT status FROM email_dispatch_queue WHERE round_no=1").fetchone()[0]
            self.assertEqual(state, "sending")
            self.assertEqual(mail.run_dispatch_tick(other, FIRST, self.smtp)["sent"], 0)
            return send(message)

        with patch.object(self.smtp, "send", sending):
            self.assertEqual(self.tick()["sent"], 1)
        self.assertEqual(len(self.smtp.sent), 1)
        self.assertEqual(self.rounds(sid)[0]["attempt_count"], 1)

    def test_blacklist_after_approval_and_bounce_without_person(self):
        sid = self.sequence()
        self.approve(sid)
        core.add_black(self.c, dict(kind="域名", value="north.test"))
        self.assertEqual(self.tick()["cancelled"], 1)
        self.assertFalse(self.smtp.sent)
        cid = core.save_company(self.c, dict(name="Bay Retail", contact_channel="buyer@bay.test", source="test"))
        mail.record_email_event(self.c, self.sequence(cid), "bounced_hard")
        with self.assertRaisesRegex(core.UserError, "硬退信"):
            self.sequence(cid)

    def test_reply_idempotent_and_atomic(self):
        sid = self.sequence()
        self.approve(sid)
        self.tick()
        self.c.execute("CREATE TRIGGER fail_task BEFORE INSERT ON tasks BEGIN SELECT RAISE(ABORT,'test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            mail.record_email_event(self.c, sid, "replied")
        self.assertEqual(mail.overview(self.c)["queued"], 2)
        self.assertFalse(core.one(self.c, "SELECT * FROM email_events WHERE event_type='replied'"))
        self.c.execute("DROP TRIGGER fail_task")
        for _ in range(2):
            mail.record_email_event(self.c, sid, "replied", actor="Reviewer")
        self.assertEqual([q["status"] for q in self.rounds(sid)], ["sent_accepted", "cancelled", "cancelled"])
        self.assertEqual([t["action"] for t in core.task_list(self.c)], ["处理客户回复"])
        self.assertEqual(self.tick(SECOND)["sent"], 0)

    def test_unsubscribe_rejected_and_bounce(self):
        sid = self.sequence()
        self.approve(sid)
        self.tick()
        mail.record_email_event(self.c, sid, "unsubscribed")
        self.assertEqual(core.people_of(self.c, 1)[0]["stopped"], 1)
        self.assertEqual(self.tick(SECOND)["sent"], 0)
        with self.assertRaises(core.UserError):
            self.sequence(1)
        cid = core.save_company(self.c, dict(name="Other", source="test", contact_channel="m@other.test"))
        mail.record_email_event(self.c, self.sequence(cid), "rejected")
        self.assertTrue(core.company_stopped(self.c, cid))
        cid = self.lead("Sunrise", "x@sunrise.test")
        sid = self.sequence(cid)
        self.approve(sid)
        self.smtp = mail.MockSmtpTransport(temp_error=True)
        self.assertEqual(self.tick()["failed"], 1)
        self.smtp = mail.MockSmtpTransport(bounced_hard=True)
        self.assertEqual(self.tick()["bounced_hard"], 1)
        self.assertEqual([q["status"] for q in self.rounds(sid)], ["bounced_hard", "cancelled", "cancelled"])
        self.assertEqual(core.people_of(self.c, cid)[0]["stopped"], 1)
        self.assertEqual(self.c.execute("SELECT count(*) FROM contact_logs").fetchone()[0], 1)

    def test_config_rejects_plaintext(self):
        for field in ("password", "secret", "token", "PASSWORD", "smtp_password", "api_token"):
            with self.assertRaises(core.UserError):
                mail.save_smtp_config(self.c, {field: "synthetic"})
        self.assertFalse(core.one(self.c, "SELECT * FROM settings"))
        cfg = mail.save_smtp_config(self.c, {"mode": "smtp", "host": "smtp.sender.test", "sender_email": "service@sender.test",
                                              "password_env_var": "SYNTHETIC_MISSING"})
        self.assertEqual(cfg, mail.get_smtp_config(self.c))
        with patch.dict(os.environ, {}, clear=True), patch("smtplib.SMTP_SSL") as smtp:
            with self.assertRaises(core.UserError):
                mail.RealSmtpTransport(cfg).send({})
            smtp.assert_not_called()

    def test_http_handler(self):
        def request(path, data=None, code=200, employee=None):
            body = json.dumps(data).encode() if data is not None else b""
            handler = Mock(employee=employee, path="/api/" + path)
            handler.headers = {"Content-Length": str(len(body))}
            handler.rfile = io.BytesIO(body)
            handler._local_origin.return_value = True
            with patch.object(server, "CONN", self.c), patch.object(server, "daily_backup"):
                server.Handler._handle(handler, "POST" if data is not None else "GET")
            status, result = handler._send.call_args.args
            self.assertEqual(status, code, result)
            return result

        request("outreach/config", {"token": "synthetic"}, 400)
        request("outreach/config", {"daily_limit": 9}, 403, "Employee")
        request("outreach/config", {"daily_limit": 5})
        self.assertEqual(request("outreach/config")["daily_limit"], 5)
        request("outreach/import-dot", {"file_path": "not-allowed.csv"}, 400)
        response = request("outreach/import-dot", {"csv_text": "公司名称,邮箱\nOak Knits,a@oak.test"})
        cid = response["company_ids"][0]
        request("outreach/import-dot", {"records": [{"company_name": "Oak Knits", "email": "a@oak.test"}]})
        sid = request("outreach/sequences", {"company_id": cid, "by": "forged"}, employee="Employee")["id"]
        seq = request("outreach/sequences")[0]
        self.assertEqual(seq["created_by"], "Employee")
        path = f"outreach/sequences/{sid}/"
        request(path + "approve-queue", {}, 400)
        for q in seq["rounds"]:
            request("drafts/%d/status" % q["draft_id"], {"status": "可使用"})
        request(path + "approve-queue", {})
        request(path + "approve-queue", {}, 400)
        self.assertEqual(request("outreach/overview")["queued"], 3)
        with self.c:
            self.c.execute("UPDATE email_dispatch_queue SET scheduled_at_utc=? WHERE round_no=1", ("2001-01-01",))
        with patch("smtplib.SMTP_SSL") as smtp, patch("smtplib.SMTP") as starttls:
            self.assertEqual(request("outreach/dispatch-tick", {"mode": "mock"})["sent"], 1)
            smtp.assert_not_called()
            starttls.assert_not_called()
        request(path + "event", {"event_type": "replied"})
        self.assertEqual(request("outreach/sequences")[0]["status"], "stopped_replied")
        self.assertEqual(request("outreach/overview")["queued"], 0)


if __name__ == "__main__":
    unittest.main()
