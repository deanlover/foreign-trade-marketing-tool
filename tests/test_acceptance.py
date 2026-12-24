# -*- coding: utf-8 -*-
"""整合需求 V1 第 11 节 AC-01–AC-12 的补充自动测试（v1.1 补差）。全部使用合成数据。
AC-13（三人岗位演练）需要人工完成，不在这里。

运行：python -m unittest discover -s tests -v
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core  # noqa: E402

FIRST = ("Hi, we are interested in your baby knit set. We need 500 sets, 100% cotton, with our own label, "
         "sizes 6-24 months, delivered to London in November. Please send the price and sample cost/time.")
SECOND = ("Thanks. Two pieces per set, no hat. Two colors, 250 sets each: 60/65/65/60 per size. "
          "One label per piece. Target delivery London by 30 November 2026.")


class Base(unittest.TestCase):
    def setUp(self):
        self.c = core.connect(":memory:")
        self.pid = core.save_product(self.c, {
            "name": "【合成】婴儿针织套装", "category": "婴儿", "material": "100% cotton", "material_status": "待核实",
            "moq": "50 sets", "moq_status": "已核实", "moq_custom": "200 pcs per design", "moq_custom_status": "待核实",
            "sizes": "6-24 months", "sizes_status": "待核实", "measurements": "包装尺寸 30x20cm（不是成衣测量）",
            "source_ref": "合成：资料卡", "source_version": "2026-09-18", "is_synthetic": 1})
        self.cid = core.save_company(self.c, {"name": "【合成】伦敦客户", "region": "待核", "source": "合成",
                                              "status": "适合跟进", "is_synthetic": 1})
        self.iid = core.create_inquiry(self.c, {"company_id": self.cid, "title": "婴儿套装 500 套",
                                                "product_ids": [self.pid], "raw_text": FIRST, "is_synthetic": 1})

    def tearDown(self):
        self.c.close()

    def draft(self, did):
        return core.one(self.c, "SELECT * FROM drafts WHERE id=?", (did,))


class AC01_来源可回查(Base):
    def test_source_and_history(self):
        p = core.one(self.c, "SELECT * FROM products WHERE id=?", (self.pid,))
        self.assertEqual(p["source_version"], "2026-09-18")
        core.save_product(self.c, {"material": "95% cotton 5% spandex", "material_basis": "合成：新标签"}, self.pid, who="曹林娜")
        h = core.product_history(self.c, self.pid)
        self.assertTrue(any(x["field"] == "material" and x["old_value"] == "100% cotton" and x["changed_by"] == "曹林娜" for x in h))

    def test_status_values_checked(self):
        with self.assertRaises(core.UserError):
            core.save_product(self.c, {"sizes_status": "差不多"}, self.pid)


class AC02_不越权承诺(Base):
    def test_unverified_not_promised_and_moq_not_swapped(self):
        out = core.public_export(self.c)[0]
        self.assertEqual(out["成分"], "待核")
        self.assertEqual(out["普通起订量"], "50 sets")           # 已核实的普通 MOQ
        self.assertEqual(out["定制起订量"], "按款式与项目确认")  # 定制 MOQ 未核实，不用普通 MOQ 代替
        self.assertEqual(out["尺码"], "按款式与项目确认")
        self.assertNotIn("30x20", json.dumps(out, ensure_ascii=False))  # 包装尺寸不当成衣测量输出
        body = self.draft(core.generate_draft(self.c, "产品介绍", product_ids=[self.pid]))["body"]
        self.assertNotIn("100% cotton", body)
        self.assertNotIn("200 pcs", body)
        self.assertNotIn("6-24 months", body)

    def test_set_vs_piece_not_converted(self):
        q = core.inquiry_detail(self.c, self.iid)
        self.assertEqual(q["current"]["数量"]["value"], "500 sets")  # 套不改成件


class AC03_不补年份和注册地(Base):
    def test_no_year_no_registration(self):
        q = core.inquiry_detail(self.c, self.iid)
        self.assertIn("未给年份", q["current"]["目标日期"]["value"])
        self.assertIn("不等于客户注册地", q["current"]["目标市场/目的地"]["value"])
        self.assertIn("具体日期与年份", q["missing"])
        body = self.draft(core.generate_draft(self.c, "追问", inquiry_id=self.iid))["body"]
        self.assertNotRegex(body, r"20\d\d")
        self.assertIn("待补", body)  # 收件人未知，留占位，不编造

    def test_draft_without_recipient_cannot_be_ready(self):
        did = core.generate_draft(self.c, "追问", inquiry_id=self.iid)
        with self.assertRaises(core.UserError) as cm:
            core.set_draft_status(self.c, did, "可使用")
        self.assertIn("缺收件对象", str(cm.exception))

    def test_second_message_keeps_first(self):
        core.add_message(self.c, self.iid, {"raw_text": SECOND})
        q = core.inquiry_detail(self.c, self.iid)
        self.assertEqual(len(q["messages"]), 2)
        self.assertEqual(q["messages"][0]["raw_text"], FIRST)
        self.assertEqual(len(q["req"]["目标日期"]), 2)
        self.assertIn("2026", q["current"]["目标日期"]["value"])


class AC04_联系人与重复(Base):
    def test_people_and_duplicate_by_person_channel(self):
        core.save_person(self.c, {"company_id": self.cid, "name": "Anna", "title": "Buyer",
                                  "channel": "anna@example.co.uk", "source": "合成"})
        core.save_person(self.c, {"company_id": self.cid, "name": "Ben", "channel": "ben@example.co.uk", "source": "合成"})
        self.assertEqual(len(core.people_of(self.c, self.cid)), 2)
        with self.assertRaises(core.DuplicateWarning):
            core.save_company(self.c, {"name": "Other Ltd", "contact_channel": "ANNA@example.co.uk", "source": "名单"})
        with self.assertRaises(core.UserError):
            core.save_person(self.c, {"company_id": self.cid, "source": "合成"})  # 姓名和渠道都没有

    def test_import_requires_source_and_creates_person(self):
        recs = core.parse_csv("公司名称,官网,联系人,职位\nA Ltd,a.com,Amy,Buyer\nB Ltd,b.com,,\n")
        pre = core.import_preview(self.c, recs)
        self.assertIn("缺来源", pre[0]["problems"])
        with self.assertRaises(core.UserError):
            core.import_records(self.c, recs)
        ids = core.import_records(self.c, recs, default_source="合成名单 2026-10")
        self.assertEqual(len(ids), 2)
        self.assertEqual(core.people_of(self.c, ids[0])[0]["name"], "Amy")
        self.assertEqual(core.one(self.c, "SELECT source FROM companies WHERE id=?", (ids[1],))["source"], "合成名单 2026-10")

    def test_profile_link(self):
        pr = core.save_profile(self.c, {"name": "英国婴童品牌", "market": "英国", "match_rules": "自有标签"})
        core.save_company(self.c, {"profile_id": pr}, self.cid, force=True)
        self.assertEqual(core.one(self.c, "SELECT profile_id FROM companies WHERE id=?", (self.cid,))["profile_id"], pr)


class AC05_实质变更重新审核(Base):
    def test_recipient_or_attachment_change_needs_review(self):
        d1 = core.generate_draft(self.c, "追问", inquiry_id=self.iid)
        d2 = core.revise_draft(self.c, d1, "Dear Anna, please confirm the sizes. Best regards",
                               meta={"recipient_text": "anna@example.co.uk"})
        core.set_draft_status(self.c, d2, "可使用")
        d3 = core.revise_draft(self.c, d2, meta={"attachments": "合成：尺码表 v2.pdf"})
        x = self.draft(d3)
        self.assertEqual(x["status"], "待审")
        self.assertIn("附件", x["recheck_reason"])
        self.assertEqual(self.draft(d2)["status"], "可使用")  # 原使用版本可回查
        self.assertEqual(self.draft(d2)["attachments"], None)

    def test_fact_versions_recorded(self):
        d = self.draft(core.generate_draft(self.c, "追问", inquiry_id=self.iid))
        self.assertIn(str(self.pid), json.loads(d["fact_versions"]))


class AC07_停止联系不再安排(Base):
    def test_stopped_company_blocks_new_actions(self):
        core.save_company(self.c, {"status": core.STOPPED}, self.cid, force=True)
        with self.assertRaises(core.UserError):
            core.save_task(self.c, {"inquiry_id": self.iid, "action": "再发一封开发信"})
        with self.assertRaises(core.UserError):
            core.generate_draft(self.c, "开发信", company_id=self.cid)
        with self.assertRaises(core.UserError):
            core.generate_draft(self.c, "追问", inquiry_id=self.iid)
        s = core.summary(self.c, scope="合成")
        self.assertNotIn(self.iid, [i["id"] for i in s["缺下一行动的未结束事项"]])

    def test_stopped_person_cannot_be_recipient(self):
        p = core.save_person(self.c, {"company_id": self.cid, "name": "Anna", "channel": "anna@x.com", "source": "合成", "stopped": 1})
        d1 = core.generate_draft(self.c, "追问", inquiry_id=self.iid)
        d2 = core.revise_draft(self.c, d1, "Dear Anna, Best regards", meta={"recipient_contact_id": p})
        with self.assertRaises(core.UserError) as cm:
            core.set_draft_status(self.c, d2, "可使用")
        self.assertIn("停止联系", str(cm.exception))

    def test_cancel_needs_reason_and_closes(self):
        t = core.save_task(self.c, {"inquiry_id": self.iid, "action": "追问"})
        with self.assertRaises(core.UserError):
            core.save_task(self.c, {"status": "取消"}, t)
        core.save_task(self.c, {"status": "取消", "reason": "客户改走 Alibaba 询盘"}, t)
        self.assertEqual(core.task_list(self.c), [])
        core.save_task(self.c, {"status": "进行中"}, core.save_task(self.c, {"inquiry_id": self.iid, "action": "核成分"}))
        self.assertEqual([x["status"] for x in core.task_list(self.c)], ["进行中"])


class AC08_单据准备与确认(Base):
    def test_stage_and_confirmer(self):
        a = core.add_document(self.c, self.iid, {"kind": "报价", "private_ref": "PRIVATE/合成报价.xlsx", "version": "v1",
                                                 "blockers": "成分、MOQ 待核"})
        self.assertEqual(core.one(self.c, "SELECT stage FROM documents WHERE id=?", (a,))["stage"], "准备单")
        with self.assertRaises(core.UserError):
            core.add_document(self.c, self.iid, {"kind": "报价", "private_ref": "PRIVATE/合成报价.xlsx", "version": "v2", "stage": "已确认"})
        b = core.add_document(self.c, self.iid, {"kind": "报价", "private_ref": "PRIVATE/合成报价.xlsx", "version": "v2",
                                                 "stage": "已确认", "confirmed_by": "曹林娜", "customer_feedback": "改测量"})
        old = core.one(self.c, "SELECT * FROM documents WHERE id=?", (a,))
        self.assertEqual((old["is_current"], old["blockers"]), (0, "成分、MOQ 待核"))
        self.assertEqual(core.one(self.c, "SELECT confirmed_by FROM documents WHERE id=?", (b,))["confirmed_by"], "曹林娜")
        self.assertNotIn("price", json.dumps(core.one(self.c, "SELECT * FROM documents WHERE id=?", (b,))).lower())


class AC09_公开隔离(Base):
    def test_forbidden_content_blocked(self):
        core.save_person(self.c, {"company_id": self.cid, "name": "Anna Smith", "channel": "anna@client.co.uk", "source": "合成"})
        core.add_document(self.c, self.iid, {"kind": "报价", "private_ref": "PRIVATE/合成成本表.xlsx", "version": "v1"})
        core.save_product(self.c, {"customization": "Logo as for 【合成】伦敦客户; contact anna@client.co.uk; cost USD 3.2"}, self.pid)
        out = json.dumps(core.public_export(self.c), ensure_ascii=False)
        for secret in ("anna@client.co.uk", "伦敦客户", "USD 3.2"):
            self.assertNotIn(secret, out)
        self.assertIn("已拦截", out)
        self.assertTrue(core.rows(self.c.execute("SELECT * FROM error_log WHERE kind='公开导出拦截'")))

    def test_unlicensed_assets_not_public(self):
        core.save_product(self.c, {"asset_refs": "D:/素材/合成_婴儿套装.jpg", "asset_license_status": "待核实"}, self.pid)
        self.assertEqual(core.public_export(self.c)[0]["素材"], "素材授权待核，暂不公开")
        core.save_product(self.c, {"asset_license_status": "已核实"}, self.pid)
        self.assertEqual(core.public_export(self.c)[0]["素材"], "D:/素材/合成_婴儿套装.jpg")

    def test_intro_draft_flags_restricted(self):
        core.save_product(self.c, {"customization": "price USD 4.5"}, self.pid)
        d = self.draft(core.generate_draft(self.c, "产品介绍", product_ids=[self.pid]))
        self.assertTrue(any("受限内容" in x for x in json.loads(d["internal_checks"])))


class AC10_断链与失败(Base):
    def test_broken_link_detected(self):
        tmp = tempfile.mkdtemp()
        try:
            good = os.path.join(tmp, "合成样品单.xlsx")
            open(good, "w").close()
            core.add_document(self.c, self.iid, {"kind": "样品", "private_ref": good, "version": "v1"})
            core.add_document(self.c, self.iid, {"kind": "报价", "private_ref": os.path.join(tmp, "不存在.xlsx"), "version": "v1"})
            links = {d["kind"]: d["link"] for d in core.inquiry_detail(self.c, self.iid)["documents"]}
            self.assertEqual(links["样品"], "可找到")
            self.assertTrue(links["报价"].startswith("找不到"))
            self.assertEqual(len(core.summary(self.c, scope="合成")["引用断链"]), 1)
            self.assertEqual(core.link_status("共享盘里的报价表"), "非本机路径，未检查")
        finally:
            shutil.rmtree(tmp)

    def test_contact_with_unapproved_draft_rejected(self):
        did = core.generate_draft(self.c, "追问", inquiry_id=self.iid)
        with self.assertRaises(core.UserError):
            core.record_contact(self.c, {"inquiry_id": self.iid, "draft_id": did, "channel": "独立站邮件系统",
                                         "contacted_at": "2026-10-17T09:00"})
        self.assertFalse(core.inquiry_detail(self.c, self.iid)["contacted"])


class AC11_模拟真实分开(Base):
    def test_synthetic_and_real_separate(self):
        real = core.save_company(self.c, {"name": "真实测试公司", "source": "名单", "owner": "曹林娜"})
        core.save_task(self.c, {"company_id": real, "action": "核官网", "owner": "曹林娜"})
        s_real = core.summary(self.c)
        self.assertEqual([c["id"] for c in s_real["新增公司"]], [real])
        self.assertEqual(s_real["计数"]["新增咨询原文"], 0)
        s_syn = core.summary(self.c, scope="合成")
        self.assertEqual([c["id"] for c in s_syn["新增公司"]], [self.cid])
        self.assertEqual(s_syn["计数"]["新增咨询原文"], 1)
        self.assertEqual(len(core.summary(self.c, scope="全部")["新增公司"]), 2)
        self.assertEqual(len(s_real["未结束任务"]), 1)
        self.assertEqual(len(s_syn["未结束任务"]), 0)

    def test_owner_and_period(self):
        core.save_company(self.c, {"name": "曹飞的线索", "source": "名单", "owner": "曹飞"})
        self.assertEqual(len(core.summary(self.c, owner="曹林娜")["新增公司"]), 0)
        self.assertEqual(len(core.summary(self.c, owner="曹飞")["新增公司"]), 1)
        self.assertIn("本周", core.summary(self.c, week=True)["范围"])
        self.assertEqual(len(core.summary(self.c, start="2020-01-01", end="2020-01-31")["新增公司"]), 0)


class AC12_不接网站邮箱走完全流程(Base):
    def test_full_flow(self):
        p = core.save_person(self.c, {"company_id": self.cid, "name": "Anna", "channel": "anna@example.co.uk", "source": "合成：客户来信"})
        d1 = core.generate_draft(self.c, "追问", inquiry_id=self.iid, who="曹林娜")
        d2 = core.revise_draft(self.c, d1, "Dear Anna,\nCould you confirm the set composition and sizes?\nBest regards,\nLinna",
                               "曹林娜", {"recipient_contact_id": p, "subject": "Baby knit set inquiry"})
        core.set_draft_status(self.c, d2, "可使用", "曹林娜")
        core.record_contact(self.c, {"inquiry_id": self.iid, "draft_id": d2, "person_id": p, "channel": "独立站邮件系统",
                                     "contacted_at": "2026-10-17T10:00", "result": "已人工发出，送达未知",
                                     "result_basis": "邮件系统发件箱截图（合成）", "recorded_by": "曹林娜"})
        core.save_task(self.c, {"inquiry_id": self.iid, "action": "检查客户回复", "due_date": "2026-10-20", "owner": "曹林娜"})
        core.add_message(self.c, self.iid, {"raw_text": SECOND, "channel": "独立站邮件系统"})
        core.add_document(self.c, self.iid, {"kind": "样品", "private_ref": "PRIVATE/合成样品准备单", "version": "v1",
                                             "blockers": "测量表、标签稿待客户提供"})
        q = core.inquiry_detail(self.c, self.iid)
        self.assertTrue(q["contacted"])
        self.assertEqual(q["contacts"][0]["result_basis"], "邮件系统发件箱截图（合成）")
        self.assertEqual(q["status"], "待补资料")  # 联系、来信都不自动推进需求状态
        s = core.summary(self.c, scope="合成")
        self.assertEqual(s["计数"]["人工联系"], 1)
        self.assertEqual(s["计数"]["已确认样品单"], 0)
        self.assertEqual(s["计数"]["交易跟进中"], 0)
        self.assertEqual(core.summary(self.c)["计数"]["人工联系"], 0)  # 真实数据不因演练增加


class G4_备份与恢复(unittest.TestCase):
    def test_backup_restore_roundtrip(self):
        tmp = tempfile.mkdtemp()
        try:
            db = os.path.join(tmp, "marketing.db")
            c = core.connect(db)
            core.save_company(c, {"name": "备份前公司", "source": "合成"})
            b = core.backup_db(c, tmp)
            self.assertTrue(core.latest_backup_today(tmp))
            core.save_company(c, {"name": "备份后公司", "source": "合成"})
            c.close()
            r = core.restore_db(tmp, b["name"])
            self.assertTrue(os.path.exists(r["previous_saved_as"]))
            c = core.connect(db)
            names = [x["name"] for x in core.rows(c.execute("SELECT name FROM companies"))]
            c.close()
            self.assertEqual(names, ["备份前公司"])
            with self.assertRaises(core.UserError):
                core.restore_db(tmp, "不存在.db")
        finally:
            shutil.rmtree(tmp)

    def test_v1_database_upgrades(self):
        """v1 的旧库：补新列、旧草稿状态改名，原数据不丢。"""
        tmp = tempfile.mkdtemp()
        try:
            db = os.path.join(tmp, "marketing.db")
            old = sqlite3.connect(db)
            old.executescript("""
            CREATE TABLE products (id INTEGER PRIMARY KEY, code TEXT, name TEXT NOT NULL, category TEXT, material TEXT,
              material_basis TEXT, material_status TEXT DEFAULT '待核实', moq TEXT, moq_status TEXT DEFAULT '待核实',
              sample_terms TEXT, sample_status TEXT DEFAULT '待核实', lead_time TEXT, lead_status TEXT DEFAULT '待核实',
              sizes TEXT, customization TEXT, asset_refs TEXT, asset_license_status TEXT DEFAULT '待核实', source_ref TEXT,
              source_version TEXT, conflicts TEXT, verified_by TEXT, verified_at TEXT, notes TEXT,
              is_synthetic INTEGER DEFAULT 0, created_at TEXT, updated_at TEXT);
            INSERT INTO products (name, sizes) VALUES ('旧产品', 'S-XL');
            CREATE TABLE drafts (id INTEGER PRIMARY KEY, inquiry_id INTEGER, company_id INTEGER, product_ids TEXT DEFAULT '[]',
              kind TEXT, version INTEGER DEFAULT 1, parent_id INTEGER, body TEXT, internal_checks TEXT DEFAULT '[]',
              status TEXT DEFAULT '草稿', needs_recheck INTEGER DEFAULT 0, recheck_reason TEXT,
              based_on_message_id INTEGER, created_by TEXT, created_at TEXT);
            INSERT INTO drafts (kind, body, status) VALUES ('追问', '旧草稿', '已核准');
            """)
            old.commit()
            old.close()
            c = core.connect(db)
            p = core.one(c, "SELECT * FROM products")
            self.assertEqual((p["name"], p["sizes"], p["sizes_status"]), ("旧产品", "S-XL", "待核实"))
            self.assertEqual(core.one(c, "SELECT status FROM drafts")["status"], "可使用")
            core.save_person(c, {"company_id": core.save_company(c, {"name": "新公司", "source": "合成"}), "name": "X", "source": "合成"})
            c.close()
        finally:
            shutil.rmtree(tmp)


class 复核问题回归(Base):
    """独立复核发现的问题，修复后防止再出现。"""
    def test_stop_cannot_be_bypassed(self):
        other = core.save_company(self.c, {"name": "正常公司", "source": "合成", "status": "适合跟进"})
        core.save_company(self.c, {"status": core.STOPPED}, self.cid, force=True)
        with self.assertRaises(core.UserError):
            core.generate_draft(self.c, "追问", inquiry_id=self.iid, company_id=other)
        with self.assertRaises(core.UserError):
            core.save_task(self.c, {"inquiry_id": self.iid, "company_id": other, "action": "x"})

    def test_closed_task_cannot_reopen_after_stop(self):
        t = core.save_task(self.c, {"inquiry_id": self.iid, "action": "追问"})
        core.save_task(self.c, {"status": "取消", "reason": "合成"}, t)
        core.save_company(self.c, {"status": core.STOPPED}, self.cid, force=True)
        with self.assertRaises(core.UserError):
            core.save_task(self.c, {"status": "待处理"}, t)

    def test_product_change_demotes_ready_draft(self):
        d1 = core.generate_draft(self.c, "追问", inquiry_id=self.iid)
        d2 = core.revise_draft(self.c, d1, "Dear Anna, Best regards", meta={"recipient_text": "anna@x.com"})
        core.set_draft_status(self.c, d2, "可使用")
        core.save_product(self.c, {"material": "95% cotton"}, self.pid)
        self.assertEqual(self.draft(d2)["status"], "需修改")
        with self.assertRaises(core.UserError):
            core.record_contact(self.c, {"inquiry_id": self.iid, "draft_id": d2, "channel": "邮件", "contacted_at": "2026-10-17T09:00"})

    def test_short_names_prices_and_sizes(self):
        core.save_company(self.c, {"name": "优衣库", "source": "合成"}, force=True)
        core.save_product(self.c, {"customization": "给优衣库做过自有标签", "sizes": "80-90-100-110-120", "sizes_status": "已核实"}, self.pid)
        out = core.public_export(self.c)[0]
        self.assertNotIn("优衣库", out["可定制项"])
        self.assertEqual(out["尺码"], "80-90-100-110-120")
        for t in ("price 3.5/pc", "12.5 dollars", "HKD 30", "unit cost 4", "每件 25 块"):
            self.assertTrue(core.scan_public(t, set()), t)

    def test_backups_same_second_and_restore_point_listed(self):
        tmp = tempfile.mkdtemp()
        try:
            c = core.connect(os.path.join(tmp, "marketing.db"))
            a, b = core.backup_db(c, tmp), core.backup_db(c, tmp)
            self.assertNotEqual(a["name"], b["name"])
            c.close()
            r = core.restore_db(tmp, a["name"])
            self.assertIn(os.path.basename(r["previous_saved_as"]), [x["name"] for x in core.list_backups(tmp)])
        finally:
            shutil.rmtree(tmp)


class 合成演练(unittest.TestCase):
    def test_seed_is_scenario_7(self):
        c = core.connect(":memory:")
        r = core.seed_demo(c)
        q = core.inquiry_detail(c, r["inquiry_id"])
        self.assertEqual(q["current"]["数量"]["value"], "500 sets")
        self.assertIn("未给年份", q["current"]["目标日期"]["value"])
        self.assertEqual(core.summary(c)["计数"]["新增公司"], 0)  # 真实汇总不含合成
        self.assertEqual(core.summary(c, scope="合成")["计数"]["新增公司"], 1)
        c.close()


if __name__ == "__main__":
    unittest.main()
