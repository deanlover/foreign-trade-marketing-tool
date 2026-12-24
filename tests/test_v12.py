# -*- coding: utf-8 -*-
"""v1.2 测试：客户档案、跟进小记、流转记录、黑名单、粘贴导入、本机模型对接、独立站导入口。全部合成数据。
本机模型用一个假的 Ollama 服务代替，不需要真的装模型。
"""
import json
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core  # noqa: E402
import llm  # noqa: E402

ALI_CUSTOMER_PAGE = """<html><head><style>.x{}</style><script>var a=1;</script></head><body>
<div>客户详情</div><div>【合成】Nordic Kids Wear AB</div><div>业务员：曹林娜</div>
<td>邮箱</td><td>buyer@nordic-kids.example</td><td>国家/地区</td><td>Sweden</td>
<p>Hi, we need 500 baby knit sets, organic cotton.</p></body></html>"""


class FakeOllama(BaseHTTPRequestHandler):
    reply = {}
    seen = []

    def log_message(self, *a):
        pass

    def _send(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send({"models": [{"name": "qwen3:14b", "size": 9300000000},
                               {"name": "deepseek-v4-pro:cloud", "size": 0, "remote_host": "https://ollama.com"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path=='/api/show':return self._send({'capabilities':['completion']})
        FakeOllama.seen.append(body)
        self._send({"message": {"content": json.dumps(FakeOllama.reply, ensure_ascii=False)}})


class Base(unittest.TestCase):
    def setUp(self):
        self.c = core.connect(":memory:")
        self.old_host = os.environ.get("OLLAMA_HOST")

    def tearDown(self):
        self.c.close()
        if self.old_host is None:
            os.environ.pop("OLLAMA_HOST", None)
        else:
            os.environ["OLLAMA_HOST"] = self.old_host

    def company(self, **kw):
        d = {"name": "【合成】测试客户", "source": "合成", "is_synthetic": 1}
        d.update(kw)
        return core.save_company(self.c, d, force=True)

    def fake(self, reply):
        FakeOllama.reply, FakeOllama.seen = reply, []
        srv = HTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        os.environ["OLLAMA_HOST"] = "http://127.0.0.1:%d" % srv.server_address[1]


class CustomerArchive(Base):
    def test_enums_validated(self):
        with self.assertRaises(core.UserError):
            self.company(stage="大客户")
        with self.assertRaises(core.UserError):
            self.company(follow_tags=["随便写"])
        cid = self.company(stage="样单客户", intent="高", follow_tags="待寄样,待报价", source_type="阿里询盘")
        c = core.one(self.c, "SELECT * FROM companies WHERE id=?", (cid,))
        self.assertEqual(json.loads(c["follow_tags"]), ["待寄样", "待报价"])

    def test_owner_change_logged_and_batch(self):
        cid = self.company(owner="曹林娜")
        core.save_company(self.c, {"owner": "曹飞", "by": "段春明", "owner_reason": "按产品分配"}, cid, force=True)
        cid2 = self.company(name="【合成】第二家", owner="曹林娜")
        core.batch_update(self.c, [cid, cid2], {"owner": "段春明", "stage": "询盘客户"}, "段春明")
        log = core.rows(self.c.execute("SELECT * FROM owner_log ORDER BY id"))
        self.assertEqual([(x["from_owner"], x["to_owner"]) for x in log],
                         [("曹林娜", "曹飞"), ("曹飞", "段春明"), ("曹林娜", "段春明")])
        self.assertEqual(log[0]["reason"], "按产品分配")
        with self.assertRaises(core.UserError):
            core.batch_update(self.c, [cid], {"owner": "外人"})

    def test_trash_hides_from_list_and_summary(self):
        cid = self.company(is_synthetic=0)
        core.batch_update(self.c, [cid], {"trashed": 1})
        self.assertEqual(core.companies_list(self.c), [])
        self.assertEqual(len(core.companies_list(self.c, trashed=True)), 1)
        self.assertEqual(core.summary(self.c)["计数"]["新增公司"], 0)
        core.batch_update(self.c, [cid], {"trashed": 0})
        self.assertEqual(core.summary(self.c)["计数"]["新增公司"], 1)

    def test_follow_note(self):
        cid = self.company()
        core.add_follow_note(self.c, {"company_id": cid, "status": "洽谈中", "tags": ["报价未回复"], "text": "等对方回复", "by": "曹林娜"})
        d = core.company_detail(self.c, cid)
        self.assertEqual(d["company"]["follow_status"], "洽谈中")
        self.assertTrue(d["company"]["last_note_at"])
        self.assertEqual(len(d["notes"]), 1)
        self.assertEqual(d["contacts"], [])  # 小记不等于已联系客户
        with self.assertRaises(core.UserError):
            core.add_follow_note(self.c, {"company_id": cid, "text": "x" * 1001})
        with self.assertRaises(core.UserError):
            core.add_follow_note(self.c, {"company_id": cid})

    def test_summary_distributions(self):
        self.company(is_synthetic=0, stage="成交客户", source_type="独立站表单", region="Sweden")
        s = core.summary(self.c)
        self.assertEqual(s["客户按阶段"]["成交客户"], 1)
        self.assertEqual(s["客户按来源"], {"独立站表单": 1})

    def test_categories(self):
        core.add_category(self.c, "婴儿开衫")
        self.assertEqual(core.add_category(self.c, "婴儿开衫"), ["婴儿开衫"])

    def test_blacklist_hint_only(self):
        core.add_black(self.c, {"kind": "域名", "value": "@spam.example"})
        core.add_black(self.c, {"kind": "邮箱", "value": "X@Bad.example"})
        hits = core.blacklist_hits(self.c, emails=["a@spam.example", "x@bad.example"])
        self.assertEqual(len(hits), 2)
        cid = self.company(contact_channel="a@spam.example")  # 只提示，不拦截入库
        self.assertTrue(core.company_detail(self.c, cid)["blacklist_hits"])

    def test_v11_database_upgrades(self):
        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            old = sqlite3.connect(path)
            old.executescript("""CREATE TABLE companies (id INTEGER PRIMARY KEY, name TEXT NOT NULL, website TEXT, website_norm TEXT,
              region TEXT, buyer_type TEXT, contact_channel TEXT, contact_norm TEXT, source TEXT, checked_at TEXT,
              match_reason TEXT, owner TEXT, profile_id INTEGER, status TEXT DEFAULT '未核查', notes TEXT,
              is_synthetic INTEGER DEFAULT 0, created_at TEXT, updated_at TEXT);
              INSERT INTO companies (name, source) VALUES ('老客户', '旧库');""")
            old.commit()
            old.close()
            c = core.connect(path)
            r = core.one(c, "SELECT * FROM companies")
            self.assertEqual((r["name"], r["stage"], r["trashed"]), ("老客户", "未标记", 0))
            c.close()
        finally:
            os.remove(path)


class LocalModel(Base):
    def test_cloud_models_refused_and_hidden(self):
        self.assertTrue(llm.is_cloud("deepseek-v4-pro:cloud"))
        self.assertTrue(llm.is_cloud("gpt-oss:120b-cloud"))
        self.assertFalse(llm.is_cloud("qwen3:14b"))
        with self.assertRaises(llm.LLMError):
            llm.parse("询盘", "hello buyer", "glm-5.2:cloud")
        self.fake({})
        s = llm.status()
        self.assertEqual([m["name"] for m in s["models"]], ["qwen3:14b"])
        self.assertEqual(s["hidden_cloud"], ["deepseek-v4-pro:cloud"])

    def test_placeholder_values_cleared(self):
        self.fake({"company": "missing", "country": "N/A", "email": "未提及", "is_spam": True, "missing": ["尺码表", "none"],
                   "buyer_message": "spam text"})
        out, _ = llm.parse("询盘", "CONGRATULATIONS!!! SEO package only $99")
        self.assertEqual((out["company"], out["country"], out["email"]), ("", "", ""))
        self.assertEqual(out["missing"], ["尺码表"])
        self.assertTrue(out["is_spam"])

    def test_only_local_host(self):
        os.environ["OLLAMA_HOST"] = "http://192.168.1.50:11434"
        with self.assertRaises(llm.LLMError):
            llm._call("/api/tags")
        self.assertFalse(llm.status()["online"])

    def test_wildcard_bind_address_connects_via_loopback(self):
        self.fake({})
        local_host = llm.host()
        os.environ["OLLAMA_HOST"] = local_host.replace("127.0.0.1", "0.0.0.0")
        self.assertEqual(llm.host(), local_host)
        self.assertTrue(llm.status()["online"])
        os.environ["OLLAMA_HOST"] = "http://0.0.0.0.example:11434"
        with self.assertRaises(llm.LLMError):
            llm.check_local()

    def test_html_to_text(self):
        t = llm.html_to_text(ALI_CUSTOMER_PAGE)
        self.assertIn("buyer@nordic-kids.example", t)
        self.assertNotIn("var a", t)
        self.assertNotIn("<", t)

    def test_offline_falls_back_to_rules(self):
        os.environ["OLLAMA_HOST"] = "http://127.0.0.1:9"  # 没有服务
        iid = core.create_import(self.c, {"kind": "客户", "source": "阿里国际站", "raw_text": ALI_CUSTOMER_PAGE, "by": "曹林娜"})
        d = core.parse_import(self.c, iid)
        self.assertEqual(d["parsed_by"], "本地规则")
        self.assertIn("本机模型不可用", d["parse_note"])
        self.assertEqual(d["result"]["contacts"][0]["email"], "buyer@nordic-kids.example")
        self.assertEqual(d["status"], "待核")


class PasteImport(Base):
    def test_customer_import_with_model_needs_confirmation(self):
        self.fake({"company": "【合成】Nordic Kids Wear AB", "website": "nordic-kids.example", "country": "瑞典",
                   "business_type": "品牌商", "categories": ["婴儿套装"], "stage": "询盘客户",
                   "contacts": [{"name": "Anna", "title": "Buyer", "email": "buyer@nordic-kids.example", "phone": ""}],
                   "buyer_message": "Hi, we need 500 baby knit sets, organic cotton.", "notes": ""})
        iid = core.create_import(self.c, {"kind": "客户", "source": "阿里国际站", "raw_text": ALI_CUSTOMER_PAGE, "by": "曹林娜"})
        d = core.parse_import(self.c, iid)
        self.assertIn("AI 建议", d["parse_note"])
        sent = FakeOllama.seen[0]
        self.assertEqual(sent["model"], "qwen3:14b")
        self.assertFalse(sent["think"])
        self.assertIn("format", sent)
        self.assertEqual(core.one(self.c, "SELECT COUNT(*) n FROM companies")["n"], 0)  # 解析不入库
        r = core.confirm_import(self.c, iid, d["result"], "曹林娜")
        co = core.one(self.c, "SELECT * FROM companies WHERE id=?", (r["company_id"],))
        self.assertEqual((co["source_type"], co["status"], co["stage"]), ("阿里询盘", "未核查", "询盘客户"))
        self.assertIn("粘贴导入#%d" % iid, co["source"])
        self.assertEqual(core.people_of(self.c, co["id"])[0]["channel"], "buyer@nordic-kids.example")
        self.assertTrue(r["inquiry_id"])  # 页面里有买家原话，建采购事项
        self.assertEqual(core.import_detail(self.c, iid)["status"], "已入库")
        with self.assertRaises(core.UserError):
            core.confirm_import(self.c, iid, d["result"], "曹林娜")

    def test_duplicate_warning_on_confirm(self):
        self.company(name="Nordic Kids Wear AB", website="https://www.nordic-kids.example/")
        iid = core.create_import(self.c, {"kind": "客户", "source": "邮件", "raw_text": "Nordic Kids Wear AB www.nordic-kids.example"})
        data = {"company": "Nordic Kids Wear AB", "website": "nordic-kids.example"}
        self.assertTrue(core.import_detail(self.c, iid)["hints"]["duplicates"] == [])  # 原文未解析前没有提示
        with self.assertRaises(core.DuplicateWarning):
            core.confirm_import(self.c, iid, data, "曹林娜")
        r = core.confirm_import(self.c, iid, data, "曹林娜", force=True)
        self.assertTrue(r["company_id"])

    def test_product_import_is_candidate_and_conflict_not_overwritten(self):
        page = "Baby Knit Set ZQ-B01 100% cotton MOQ 50 sets https://www.alibaba.com/product-detail/x_1.html"
        iid = core.create_import(self.c, {"kind": "产品", "source": "阿里国际站", "raw_text": page})
        r = core.confirm_import(self.c, iid, {"name": "【合成】婴儿针织套装", "code": "ZQ-B01", "material": "100% cotton",
                                              "moq": "50 sets", "url": "https://www.alibaba.com/product-detail/x_1.html"}, "曹飞")
        p = core.one(self.c, "SELECT * FROM products WHERE id=?", (r["product_id"],))
        self.assertEqual((p["material_status"], p["moq_status"]), ("来源候选", "来源候选"))
        self.assertTrue(p["ali_url"].startswith("https://www.alibaba.com"))
        self.assertIsNone(core.verified(p, "material"))
        iid2 = core.create_import(self.c, {"kind": "产品", "source": "独立站", "raw_text": "ZQ-B01 organic cotton site page text",
                                           "result": {"code": "ZQ-B01"}})
        self.assertEqual(core.import_detail(self.c, iid2)["hints"]["product_same_code"]["id"], p["id"])
        r2 = core.confirm_import(self.c, iid2, {"name": "【合成】婴儿针织套装", "code": "ZQ-B01", "material": "organic cotton",
                                                "url": "https://jadeweaver.example/p/zq-b01"}, "曹飞")
        p2 = core.one(self.c, "SELECT * FROM products WHERE id=?", (p["id"],))
        self.assertTrue(r2["existing"])
        self.assertEqual(p2["material"], "100% cotton")  # 不覆盖
        self.assertIn("organic cotton", p2["conflicts"])
        self.assertEqual(p2["site_url"], "https://jadeweaver.example/p/zq-b01")
        self.assertEqual(core.one(self.c, "SELECT COUNT(*) n FROM products")["n"], 1)

    def test_inquiry_import_to_existing_company_and_spam_flag(self):
        cid = self.company()
        iid = core.create_import(self.c, {"kind": "询盘", "source": "阿里国际站", "source_type": "阿里TM",
                                          "raw_text": "We sell SEO services, cheap backlinks for your store."})
        r = core.confirm_import(self.c, iid, {"company_id": cid, "is_spam": True, "buyer_message": "We sell SEO services"}, "曹林娜")
        inq = core.one(self.c, "SELECT * FROM inquiries WHERE id=?", (r["inquiry_id"],))
        self.assertEqual((inq["company_id"], inq["is_spam"], inq["source_type"], inq["import_id"]), (cid, 1, "阿里TM", iid))

    def test_discard(self):
        iid = core.create_import(self.c, {"kind": "客户", "source": "其他", "raw_text": "nothing useful here at all"})
        core.discard_import(self.c, iid, "曹林娜", "不是客户")
        self.assertEqual(core.imports_list(self.c), [])
        with self.assertRaises(core.UserError):
            core.parse_import(self.c, iid)

    def test_short_paste_rejected(self):
        with self.assertRaises(core.UserError):
            core.create_import(self.c, {"kind": "客户", "source": "其他", "raw_text": "<div> </div>"})


class SiteIntake(Base):
    def test_intake_waits_for_review(self):
        iid = core.intake(self.c, {"name": "Anna", "email": "anna@shop.example", "company": "【合成】Shop AB", "country": "Sweden",
                                   "product": "baby cardigan", "message": "Please send catalog", "utm": "x"})
        d = core.import_detail(self.c, iid)
        self.assertEqual((d["status"], d["source"], d["source_type"], d["parsed_by"]), ("待核", "独立站", "独立站表单", "表单字段"))
        self.assertIn("utm", d["parse_note"])
        self.assertEqual(core.one(self.c, "SELECT COUNT(*) n FROM companies")["n"], 0)
        r = core.confirm_import(self.c, iid, d["result"], "曹林娜")
        self.assertEqual(core.one(self.c, "SELECT source_type FROM companies WHERE id=?", (r["company_id"],))["source_type"], "独立站表单")
        with self.assertRaises(core.UserError):
            core.intake(self.c, {"name": "no message"})


class DraftLinks(Base):
    def test_link_follows_customer_source(self):
        pid = core.save_product(self.c, {"name": "【合成】开衫", "material": "cotton", "material_status": "已核实",
                                         "site_url": "https://jadeweaver.example/p/1", "ali_url": "https://www.alibaba.com/product-detail/p1.html",
                                         "is_synthetic": 1})
        ali = self.company(name="【合成】阿里客户", source_type="阿里询盘", status="适合跟进", match_reason="合成")
        site = self.company(name="【合成】自找客户", source_type="人工搜索", status="适合跟进", match_reason="合成")
        d1 = core.one(self.c, "SELECT body FROM drafts WHERE id=?", (core.generate_draft(self.c, "开发信", company_id=ali, product_ids=[pid]),))
        d2 = core.one(self.c, "SELECT body FROM drafts WHERE id=?", (core.generate_draft(self.c, "开发信", company_id=site, product_ids=[pid]),))
        self.assertIn("alibaba.com", d1["body"])
        self.assertNotIn("jadeweaver", d1["body"])
        self.assertIn("jadeweaver.example", d2["body"])


if __name__ == "__main__":
    unittest.main()


class FetchAndSignature(Base):
    def serve(self, body, ctype="text/html; charset=utf-8"):
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                data = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        return "http://127.0.0.1:%d/page.html" % srv.server_address[1]

    def test_fetch_public_page(self):
        url = self.serve("<html><head><title>Baby Cardigan ZQ-B07</title></head><body><script>x()</script>"
                         "<h1>Baby Cardigan</h1><p>100% organic cotton, sizes 3-24M. " + "Soft knit. " * 30 + "</p></body></html>")
        text, title = llm.fetch_url(url)
        self.assertEqual(title, "Baby Cardigan ZQ-B07")
        self.assertIn("organic cotton", text)
        self.assertNotIn("x()", text)

    def test_fetch_alibaba_wall_detected(self):
        url = self.serve('<a id="a-link"></a><script>link.href = host + "…/_____tmd_____/page/login_jump?rand=…"</script>')
        with self.assertRaises(llm.FetchError) as cm:
            llm.fetch_url(url)
        self.assertIn("送入外贸工具", str(cm.exception))
        with self.assertRaises(llm.FetchError):
            llm.fetch_url("ftp://x")
        with self.assertRaises(llm.FetchError):
            llm.fetch_url(self.serve("<html><body>tiny</body></html>"))

    def test_strip_platform(self):
        out = llm.strip_platform("Kids Sweater OEM\nUS $12.50 - 15.80 /piece\nTrade Assurance protects your order\n"
                                 "Material: 100% cotton\nMaterial: 100% cotton\nChat now\nMOQ 100 pieces\nContact supplier")
        self.assertEqual(out, "Kids Sweater OEM\nMaterial: 100% cotton\nMOQ 100 pieces")

    def test_description_import_and_intro_draft(self):
        iid = core.create_import(self.c, {"kind": "产品", "source": "阿里国际站", "raw_text": "Kids Sweater ZQ-K9 100% cotton page text here"})
        r = core.confirm_import(self.c, iid, {"name": "【合成】儿童套头衫", "code": "ZQ-K9", "material": "100% cotton",
                                              "description": "Soft cotton crew neck for kids, ribbed cuffs.", "url": "https://www.alibaba.com/product-detail/k9.html"}, "曹飞")
        p = core.one(self.c, "SELECT * FROM products WHERE id=?", (r["product_id"],))
        self.assertEqual(p["description"], "Soft cotton crew neck for kids, ribbed cuffs.")
        did = core.generate_draft(self.c, "产品介绍", product_ids=[p["id"]])
        body = core.one(self.c, "SELECT body FROM drafts WHERE id=?", (did,))["body"]
        self.assertIn("Description: Soft cotton crew neck", body)
        self.assertNotIn("Best regards", body)  # 没设置落款时产品介绍不带联系方式

    def test_signature_fills_placeholders(self):
        core.set_setting(self.c, "sig_name", "Cao Linna")
        core.set_setting(self.c, "sig_company", "【合成】Jade Weaver Textiles")
        core.set_setting(self.c, "sig_contact", "sales@jadeweaver.example\nwww.jadeweaver.example")
        core.set_setting(self.c, "sig_intro", "We are a knitwear factory in Hebei with 20 years of OEM experience.")
        cid = self.company(status="适合跟进", match_reason="合成")
        pid = core.save_product(self.c, {"name": "【合成】开衫", "material": "cotton", "material_status": "已核实", "is_synthetic": 1})
        body = core.one(self.c, "SELECT body FROM drafts WHERE id=?", (core.generate_draft(self.c, "开发信", company_id=cid, product_ids=[pid]),))["body"]
        self.assertNotIn("[姓名]", body)
        self.assertNotIn("待补]", body.split("Best regards")[1])
        self.assertIn("Cao Linna", body)
        self.assertIn("sales@jadeweaver.example", body)
        self.assertLess(body.index("20 years of OEM"), body.index("Best regards"))
        intro = core.one(self.c, "SELECT body, internal_checks FROM drafts WHERE id=?", (core.generate_draft(self.c, "产品介绍", product_ids=[pid]),))
        self.assertIn("sales@jadeweaver.example", intro["body"])
        self.assertNotIn("邮箱", intro["internal_checks"])  # 自家联系方式不算受限内容
        core.set_setting(self.c, "sig_name", "")
        core.set_setting(self.c, "sig_company", "")
        core.set_setting(self.c, "sig_contact", "")
        body2 = core.one(self.c, "SELECT body FROM drafts WHERE id=?", (core.generate_draft(self.c, "开发信", company_id=cid, product_ids=[pid]),))["body"]
        self.assertIn("[姓名]", body2)
