# -*- coding: utf-8 -*-
"""主方案第 8 节“首版原型必须通过的演练”，逐条写成自动测试。全部使用合成数据。
v1.1 调整：草稿须审为“可使用”才能记为已发送（AC-06）；汇总默认只算真实数据，这里的合成数据用 scope="合成"（AC-11）。

运行：python -m unittest discover -s tests -v
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core  # noqa: E402

DEMO = "想做儿童纯棉毛衣，约 500 件，使用自己的标签，希望 11 月收货。"


class Base(unittest.TestCase):
    def setUp(self):
        self.c = core.connect(":memory:")
        self.pid = core.save_product(self.c, {"name": "【合成】儿童毛衣", "category": "儿童", "material": "100% cotton",
                                              "material_status": "待核实", "is_synthetic": 1})
        self.cid = core.save_company(self.c, {"name": "【合成】UK Kids", "website": "https://www.example.co.uk/about",
                                              "contact_channel": "buyer@example.co.uk", "source": "合成", "is_synthetic": 1})
        self.iid = core.create_inquiry(self.c, {"company_id": self.cid, "title": "儿童毛衣", "product_ids": [self.pid],
                                                "raw_text": DEMO, "is_synthetic": 1})

    def tearDown(self):
        self.c.close()

    def draft(self, did):
        return core.one(self.c, "SELECT * FROM drafts WHERE id=?", (did,))

    def ready(self, did, body="Dear buyer, could you confirm the sizes? Best regards"):
        """模拟业务员补好收件人和正文后另存新版本，再审为可使用。"""
        d2 = core.revise_draft(self.c, did, body, "曹林娜", {"recipient_text": "合成收件人"})
        core.set_draft_status(self.c, d2, "可使用", "曹林娜")
        return d2


class T1_成分未核不承诺(Base):
    def test_unverified_material_no_promise(self):
        d = self.draft(core.generate_draft(self.c, "追问", inquiry_id=self.iid))
        self.assertNotIn("100% cotton", d["body"].split("Styles we are considering")[1] if "Styles" in d["body"] else d["body"])
        self.assertIn("we will confirm the exact fiber composition", d["body"])
        self.assertTrue(any("成分未核实" in x for x in json.loads(d["internal_checks"])))
        p = self.draft(core.generate_draft(self.c, "产品介绍", product_ids=[self.pid]))
        self.assertNotIn("100% cotton", p["body"])

    def test_change_basis_flags_recheck(self):
        did = core.generate_draft(self.c, "追问", inquiry_id=self.iid)
        core.save_product(self.c, {"material_status": "已核实", "material_basis": "合成：成分标签照片"}, self.pid)
        d = self.draft(did)
        self.assertEqual(d["needs_recheck"], 1)
        with self.assertRaises(core.UserError):
            core.set_draft_status(self.c, did, "已核准")
        d2 = self.draft(core.generate_draft(self.c, "追问", inquiry_id=self.iid))
        self.assertIn("composition 100% cotton", d2["body"])


class T2_原文可定位且不猜年份(Base):
    def test_locate_and_separate(self):
        q = core.inquiry_detail(self.c, self.iid)
        raw = q["messages"][0]["raw_text"]
        for k, e in q["current"].items():
            self.assertEqual(raw[e["start"]:e["end"]], e["excerpt"], k)
        self.assertIn("未给年份", q["current"]["目标日期"]["value"])
        self.assertIn("具体日期与年份", q["missing"])
        self.assertEqual(q["confirmed"], {})  # 客户希望不进入公司已确认
        self.assertTrue(any("交期" in x for x in q["internal_checks"]))
        body = self.draft(core.generate_draft(self.c, "追问", inquiry_id=self.iid))["body"]
        self.assertNotRegex(body, r"20\d\d")
        self.assertNotRegex(body, r"(USD|\$|RMB|¥)\s*\d")


class T3_同公司两项需求与重复提示(Base):
    def test_two_inquiries_isolated(self):
        i2 = core.create_inquiry(self.c, {"company_id": self.cid, "title": "婴儿羊绒", "raw_text": "baby cashmere 300 pcs"})
        core.add_document(self.c, self.iid, {"kind": "报价", "private_ref": "PRIVATE/合成报价A.xlsx", "version": "v1"})
        core.save_task(self.c, {"inquiry_id": i2, "action": "核羊绒样品"})
        a, b = core.inquiry_detail(self.c, self.iid), core.inquiry_detail(self.c, i2)
        self.assertEqual(len(a["messages"]), 1)
        self.assertEqual(len(b["messages"]), 1)
        self.assertEqual(len(a["documents"]), 1)
        self.assertEqual(len(b["documents"]), 0)
        self.assertEqual(len(a["tasks"]), 0)
        self.assertEqual(len(b["tasks"]), 1)

    def test_duplicate_warning_not_merge(self):
        with self.assertRaises(core.DuplicateWarning) as cm:
            core.save_company(self.c, {"name": "UK Kids Ltd", "website": "http://example.co.uk", "source": "名单"})
        self.assertIn("官网相同", cm.exception.candidates[0]["reason"])
        pre = core.import_preview(self.c, [{"name": "X", "contact_channel": "BUYER@example.co.uk"}, {"name": "Y", "website": "y.com"},
                                           {"name": "Y2", "website": "https://y.com/"}])
        self.assertTrue(pre[0]["duplicates"])
        self.assertFalse(pre[1]["duplicates"])
        self.assertTrue(pre[2]["duplicates"])
        self.assertEqual(core.one(self.c, "SELECT COUNT(*) n FROM companies")["n"], 1)

    def test_new_message_does_not_overwrite(self):
        core.add_message(self.c, self.iid, {"raw_text": "Sorry, we need 800 pcs, wool blend please."})
        q = core.inquiry_detail(self.c, self.iid)
        self.assertEqual(len(q["req"]["数量"]), 2)
        self.assertEqual(q["req"]["数量"][0]["value"], "约 500 件")
        self.assertEqual(q["current"]["数量"]["value"], "800 pcs")


class T4_草稿版本与人工联系(Base):
    def test_versions_and_contact(self):
        d1 = core.generate_draft(self.c, "追问", inquiry_id=self.iid)
        d2 = core.revise_draft(self.c, d1, "人工改过的内容", meta={"recipient_text": "合成收件人"})
        self.assertEqual(self.draft(d2)["version"], 2)
        self.assertNotEqual(self.draft(d1)["body"], "人工改过的内容")
        self.assertFalse(core.inquiry_detail(self.c, self.iid)["contacted"])
        with self.assertRaises(core.UserError):
            core.set_draft_status(self.c, d2, "已发送")
        with self.assertRaises(core.UserError):
            core.record_contact(self.c, {"inquiry_id": self.iid, "channel": "邮箱"})  # 缺实际时间
        with self.assertRaises(core.UserError):  # 未审核的草稿不能记为已发送
            core.record_contact(self.c, {"inquiry_id": self.iid, "draft_id": d2, "channel": "邮箱", "contacted_at": "2026-10-15T10:00"})
        core.set_draft_status(self.c, d2, "可使用")
        core.record_contact(self.c, {"inquiry_id": self.iid, "draft_id": d2, "channel": "邮箱", "contacted_at": "2026-10-15T10:00"})
        q = core.inquiry_detail(self.c, self.iid)
        self.assertTrue(q["contacted"])
        self.assertEqual(q["contacts"][0]["draft_id"], d2)


class T5_任务完成不推进需求(Base):
    def test_task_done_keeps_status(self):
        t = core.save_task(self.c, {"inquiry_id": self.iid, "action": "发送追问"})
        core.save_task(self.c, {"status": "完成", "result": "已人工发送"}, t)
        q = core.inquiry_detail(self.c, self.iid)
        self.assertEqual(q["status"], "待补资料")
        s = core.summary(self.c, scope="合成")
        self.assertIn(self.iid, [i["id"] for i in s["缺下一行动的未结束事项"]])
        self.assertEqual(s["已记录交易进展"], [])
        core.save_task(self.c, {"inquiry_id": self.iid, "action": "检查客户回复", "due_date": "2026-10-20"})
        s = core.summary(self.c, scope="合成")
        self.assertNotIn(self.iid, [i["id"] for i in s["缺下一行动的未结束事项"]])
        self.assertEqual(len(s["任务完成"]), 1)


class T6_受限信息不进公开导出(Base):
    def test_public_export_clean(self):
        marker = "SECRET-COST-9999"
        core.add_message(self.c, self.iid, {"raw_text": "客户设计稿 " + marker})
        core.add_document(self.c, self.iid, {"kind": "报价", "private_ref": "PRIVATE/" + marker, "version": "v1"})
        core.set_confirmed(self.c, self.iid, "价格", marker)
        out = json.dumps(core.public_export(self.c), ensure_ascii=False)
        self.assertNotIn(marker, out)
        self.assertNotIn("UK Kids", out)
        self.assertNotIn("100% cotton", out)  # 未核实成分
        self.assertIn("待核", out)


class T7_新版本不覆盖与失败保留(Base):
    def test_doc_versions(self):
        a = core.add_document(self.c, self.iid, {"kind": "样品", "private_ref": "PRIVATE/样品单", "version": "v1", "customer_feedback": "领口太紧"})
        b = core.add_document(self.c, self.iid, {"kind": "样品", "private_ref": "PRIVATE/样品单", "version": "v2"})
        old = core.one(self.c, "SELECT * FROM documents WHERE id=?", (a,))
        self.assertEqual(old["customer_feedback"], "领口太紧")
        self.assertEqual(old["is_current"], 0)
        self.assertEqual(core.one(self.c, "SELECT * FROM documents WHERE id=?", (b,))["supersedes_id"], a)

    def test_failed_task_keeps_original(self):
        t = core.save_task(self.c, {"inquiry_id": self.iid, "action": "发样品"})
        done = core.save_task(self.c, {"inquiry_id": self.iid, "action": "追问", "status": "完成"})
        with self.assertRaises(core.UserError):
            core.save_task(self.c, {"status": "失败"}, t)  # 失败须写原因
        core.save_task(self.c, {"status": "失败", "reason": "快递退回"}, t)
        q = core.inquiry_detail(self.c, self.iid)
        self.assertEqual(q["messages"][0]["raw_text"], DEMO)
        st = {x["id"]: x["status"] for x in q["tasks"]}
        self.assertEqual(st[done], "完成")
        self.assertEqual(st[t], "失败")
        self.assertTrue(core.summary(self.c, scope="合成")["等待或失败"])

    def test_bad_write_rolls_back(self):
        with self.assertRaises(core.UserError):
            core.add_message(self.c, 999, {"raw_text": "x"})
        with self.assertRaises(core.UserError):
            core.add_message(self.c, self.iid, {"raw_text": "  "})
        self.assertEqual(len(core.inquiry_detail(self.c, self.iid)["messages"]), 1)


class T8_汇总来自同一记录(Base):
    def test_summary_from_records(self):
        did = self.ready(core.generate_draft(self.c, "追问", inquiry_id=self.iid))
        core.record_contact(self.c, {"inquiry_id": self.iid, "draft_id": did, "channel": "Alibaba", "contacted_at": "2026-10-15T09:00"})
        core.save_task(self.c, {"inquiry_id": self.iid, "action": "素材：拍细节图", "owner": "曹飞"})
        core.update_inquiry(self.c, self.iid, {"status": "需求已核实"})
        s = core.summary(self.c, scope="合成")
        self.assertEqual(len(s["草稿"]), 2)  # 规则生成 v1 与人工修改 v2
        self.assertEqual(len(s["人工联系记录"]), 1)
        self.assertEqual([i["id"] for i in s["采购事项按状态"]["需求已核实"]], [self.iid])
        self.assertEqual([t["owner"] for t in core.task_list(self.c, "曹飞")], ["曹飞"])
        self.assertFalse([k for k in s if "送达" in k or "打开率" in k])
        core.save_product(self.c, {"name": "【合成】儿童毛衣（改名）"}, self.pid)
        self.assertEqual(core.public_export(self.c)[0]["名称"], "【合成】儿童毛衣（改名）")


class T9_合成演练(unittest.TestCase):
    def test_seed(self):
        c = core.connect(":memory:")
        r = core.seed_demo(c)
        q = core.inquiry_detail(c, r["inquiry_id"])
        self.assertEqual(q["status"], "待补资料")
        self.assertEqual(len(q["drafts"]), 1)
        with self.assertRaises(core.UserError):
            core.seed_demo(c)


if __name__ == "__main__":
    unittest.main()
