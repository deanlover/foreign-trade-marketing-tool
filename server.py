# -*- coding: utf-8 -*-
"""外贸营销工具（v1.2）：本机服务。Dot 邮件默认模拟，SMTP 须另行配置并人工触发。

运行：python server.py            （或双击 启动.bat）
恢复：python server.py --restore  （或双击 恢复备份.bat，须先关闭工具窗口）
"""
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import core
import llm
import outreach_mail as mail
import sweater_batch
from d09_collect import ACTOR as SWEATER_ACTOR

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")
STATIC = os.path.join(BASE, "static")
LOCK = threading.Lock()
CONN = None
OUTREACH_TRANSPORT = None
LAST_BACKUP_DAY = None


def meta():
    return {"version": core.VERSION, "release": "2026.12.06-sweater-batches", "owners": core.OWNERS, "fact_status": core.FACT_STATUS,
            "company_status": core.COMPANY_STATUS, "inquiry_status": core.INQUIRY_STATUS, "task_status": core.TASK_STATUS,
            "draft_kinds": core.DRAFT_KINDS, "draft_status": core.DRAFT_STATUS, "doc_kinds": core.DOC_KINDS,
            "doc_stages": core.DOC_STAGES, "categories": core.CATEGORIES, "languages": core.LANGUAGES,
            "web_env": core.WEB_ENV, "web_priority": core.WEB_PRIORITY, "web_status": core.WEB_STATUS,
            "scopes": core.SCOPES, "stages": core.CUSTOMER_STAGES, "follow_status": core.FOLLOW_STATUS,
            "follow_tags": core.FOLLOW_TAGS, "intents": core.INTENTS, "source_types": core.SOURCE_TYPES,
            "business_types": core.BUSINESS_TYPES, "import_kinds": core.IMPORT_KINDS, "import_sources": core.IMPORT_SOURCES,
            "black_kinds": core.BLACK_KINDS, "flags": core.FLAGS, "intake_fields": core.INTAKE_FIELDS}


def daily_backup():
    """每天第一次使用时自动备份一次（启动时也备份）。"""
    global LAST_BACKUP_DAY
    day = core.now()[:10]
    if LAST_BACKUP_DAY == day:
        return
    LAST_BACKUP_DAY = day
    if core.latest_backup_today(DATA_DIR):
        return
    try:
        b = core.backup_db(CONN, DATA_DIR, "每日自动")
        log("已自动备份：%s" % b["name"])
    except Exception as e:  # 备份失败不影响使用，但要留痕
        core.log_error(CONN, "自动备份失败", e)
        log("自动备份失败：%s" % e)


def visible_versions(conn, versions, employee):
    # Several employees can capture the same version; expose only a candidate this employee may see.
    ids = [v["id"] for v in versions]
    visible = {}
    for offset in range(0, len(ids), 400):
        group = ids[offset:offset + 400]
        marks = ",".join("?" for _ in group)
        linked = core.rows(conn.execute(
            f"SELECT version_id, import_id FROM candidate_version_inputs WHERE version_id IN ({marks}) ORDER BY import_id", group))
        for row in sweater_batch.visible_candidates(conn, linked, employee, id_key="import_id"):
            visible.setdefault(row["version_id"], row["import_id"])
    return [dict(v, import_id=visible[v["id"]]) for v in versions if v["id"] in visible]


def outreach_route(conn, method, path, body, employee):
    if not isinstance(body, dict):
        raise core.UserError("需要 JSON 对象")
    who = employee or body.get("by") or "本机"
    if not isinstance(who, str):
        raise core.UserError("操作人无效")
    if method == "GET":
        if path == "overview":
            return mail.overview(conn)
        if path == "config":
            return mail.get_smtp_config(conn)
        if path == "sequences":
            return mail.list_sequences(conn)
    if method == "POST":
        if path == "config":
            if employee:
                raise PermissionError
            return mail.save_smtp_config(conn, body)
        if path == "import-dot":
            if ("records" in body) == ("csv_text" in body):
                raise core.UserError("请选择记录列表或 CSV 文本")
            records = mail.parse_dot_csv(body["csv_text"]) if "csv_text" in body else body["records"]
            return mail.import_dot_leads(conn, records, batch_code=body.get("batch_code", ""), who=who)
        if path == "sequences":
            ids = body.get("product_ids", [])
            optional = [body[k] for k in ("person_id", "campaign_id") if body.get(k) is not None]
            if (not isinstance(ids, list) or any(type(i) is not int or not 0 < i < 2**63 for i in
                    [*ids, body.get("company_id"), *optional])
                    or not isinstance(body.get("language") or "", str)):
                raise core.UserError("客户、联系人、活动、产品编号或语言无效")
            sid = mail.create_outreach_sequence(conn, body["company_id"], body.get("campaign_id"),
                    body.get("person_id"), ids, body.get("language"), who)
            return {"id": sid}
        if path == "dispatch-tick":
            mode = mail.get_smtp_config(conn)["mode"]
            if employee and mode == "smtp":
                raise PermissionError
            if body.get("mode", "mock") != mode:
                raise core.UserError("发送通道不符，真实调度须明确指定 SMTP")
            return mail.run_dispatch_tick(conn, transport=OUTREACH_TRANSPORT, max_send=body.get("max_send"),
                                          expected_mode=mode)
        match = re.fullmatch(r"sequences/([0-9]{1,18})/(approve-queue|event)", path)
        if match:
            sid = int(match[1])
            if match[2] == "approve-queue":
                if body.get("mode", "mock") != mail.get_smtp_config(conn)["mode"]:
                    raise core.UserError("通道发生变化，请刷新后重新审核")
                mail.approve_and_queue_sequence(conn, sid, who)
            else:
                if not isinstance(body.get("detail", ""), str):
                    raise core.UserError("事件详情须为文本")
                mail.record_email_event(conn, sid, body.get("event_type"), body.get("detail", ""), who)
            return {"ok": True}
    raise core.UserError("未知邮件操作")


def route(method, path, q, body, employee=None):
    c = CONN
    m = lambda pat: re.fullmatch(pat, path)
    if path == "/api/meta":
        return meta()
    if path.startswith("/api/outreach/"):
        return outreach_route(c, method, path[len("/api/outreach/"):], body, employee)
    # 产品
    if path == "/api/products" and method == "GET":
        return core.rows(c.execute("SELECT * FROM products ORDER BY id DESC"))
    if path == "/api/products" and method == "POST":
        return {"id": core.save_product(c, body)}
    if path == "/api/products/export":
        return core.public_export(c)
    if m(r"/api/products/(\d+)") and method == "PUT":
        return {"id": core.save_product(c, body, int(m(r"/api/products/(\d+)").group(1)), body.get("by", ""))}
    if m(r"/api/products/(\d+)/history"):
        return core.product_history(c, int(m(r"/api/products/(\d+)/history").group(1)))
    # 网页只读建议
    if path == "/api/web-notes" and method == "GET":
        return core.rows(c.execute("SELECT w.*, p.name AS product_name FROM web_notes w LEFT JOIN products p ON p.id=w.product_id "
                                   "ORDER BY CASE w.status WHEN '已另行处理' THEN 1 WHEN '不处理' THEN 1 ELSE 0 END, "
                                   "CASE w.priority WHEN '高' THEN 0 WHEN '中' THEN 1 ELSE 2 END, w.id DESC"))
    if path == "/api/web-notes" and method == "POST":
        return {"id": core.save_web_note(c, body)}
    if m(r"/api/web-notes/(\d+)") and method == "PUT":
        return {"id": core.save_web_note(c, body, int(m(r"/api/web-notes/(\d+)").group(1)))}
    # 买家画像
    if path == "/api/profiles" and method == "GET":
        return core.rows(c.execute("SELECT b.*, (SELECT COUNT(*) FROM companies co WHERE co.profile_id=b.id) AS company_count "
                                   "FROM buyer_profiles b ORDER BY b.id DESC"))
    if path == "/api/profiles" and method == "POST":
        return {"id": core.save_profile(c, body)}
    if m(r"/api/profiles/(\d+)") and method == "PUT":
        return {"id": core.save_profile(c, body, int(m(r"/api/profiles/(\d+)").group(1)))}
    # 联系人
    if path == "/api/people" and method == "GET":
        return core.people_of(c, int((q.get("company_id") or ["0"])[0]))
    if path == "/api/people" and method == "POST":
        return {"id": core.save_person(c, body)}
    if m(r"/api/people/(\d+)") and method == "PUT":
        return {"id": core.save_person(c, body, int(m(r"/api/people/(\d+)").group(1)))}
    # 公司
    if path == "/api/companies" and method == "GET":
        return core.companies_list(c, (q.get("trashed") or ["0"])[0] == "1")
    if path == "/api/companies/batch" and method == "POST":
        return {"count": core.batch_update(c, body.get("ids") or [], body, body.get("by", ""))}
    if m(r"/api/companies/(\d+)") and method == "GET":
        return core.company_detail(c, int(m(r"/api/companies/(\d+)").group(1)))
    if path == "/api/follow-notes" and method == "POST":
        return {"id": core.add_follow_note(c, body)}
    if path == "/api/categories" and method == "GET":
        return core.categories(c)
    if path == "/api/categories" and method == "POST":
        return core.add_category(c, body.get("name"))
    if path == "/api/blacklist" and method == "GET":
        return core.rows(c.execute("SELECT * FROM blacklist ORDER BY id DESC"))
    if path == "/api/blacklist" and method == "POST":
        return {"id": core.add_black(c, body)}
    if m(r"/api/blacklist/(\d+)/delete") and method == "POST":
        core.remove_black(c, int(m(r"/api/blacklist/(\d+)/delete").group(1)))
        return {"ok": True}
    # AI来源默认仍为本机；网络设置只保存环境变量名。
    if path == "/api/llm" and method == "GET":
        s=llm.status()
        s['model']=core.get_setting(c,'llm_model',llm.DEFAULT_MODEL)
        s['enabled']=core.get_setting(c,'llm_enabled','1')=='1'
        s['source']=core.get_setting(c,'llm_source','local')
        config=json.loads(core.get_setting(c,'llm_network','{}'))
        s['network']=llm.network_status(config)
        return s
    if path == "/api/llm" and method == "POST":
        source=body.get('source',core.get_setting(c,'llm_source','local'))
        if source not in ('local','network'):raise core.UserError('请选择本地或网络来源')
        if 'network' in body:
            try:config=llm.network_config(body['network'])
            except llm.LLMError as e:raise core.UserError(str(e))
        else:config=json.loads(core.get_setting(c,'llm_network','{}'))
        if source=='network' and (not config or not config.get('allowed')):raise core.UserError('请配置普通网络API并勾选资料外发许可')
        if 'model' in body:
            if llm.is_cloud(body['model']):raise core.UserError('本地来源只能选择本机模型；网络服务请使用网络配置')
            core.set_setting(c,'llm_model',body['model'])
        if config:core.set_setting(c,'llm_network',json.dumps(config,ensure_ascii=False))
        core.set_setting(c,'llm_source',source)
        if 'enabled' in body:core.set_setting(c,'llm_enabled','1' if body['enabled'] else '0')
        return {'ok':True}
    if path == "/api/imports" and method == "GET":
        items = core.imports_list(c, (q.get("status") or ["待核"])[0])
        if employee:
            items = sweater_batch.visible_candidates(c, items, employee)
        return items
    if path == "/api/imports" and method == "POST":
        iid = core.create_import(c, body)
        return {"id": iid}
    r = m(r"/api/imports/(\d+)(/[a-z]+)?")
    if r:
        iid, sub = int(r.group(1)), r.group(2)
        if sub is None:
            item = core.import_detail(c, iid)
            if employee and item.get("candidate_version"):
                item["candidate_version"]["import_id"] = iid
                item["related_versions"] = visible_versions(c, item["related_versions"], employee)
            return item
        if sub == "/compare" and method == "GET":
            refs = q.get("baseline") or []
            if len(refs) != 1 or not re.fullmatch(r"[0-9]{1,18}", refs[0]):
                raise core.UserError("请选择同款对照版本")
            current = core.candidate_versions.version_for_import(c, iid)
            if current is None:
                raise core.UserError("此候选尚无已登记的来源版本")
            try:
                if employee:
                    baseline = core.candidate_versions.get_version(c, int(refs[0]))
                    if not visible_versions(c, [baseline], employee):
                        raise PermissionError("该来源版本不可用")
                return core.candidate_versions.compare_versions(c, int(refs[0]), current["id"])
            except ValueError as e:
                raise core.UserError(str(e)) from e
        if sub == "/confirm" and method == "POST":
            return core.confirm_import(c, iid, body.get("data") or {}, body.get("by", ""), bool(body.get("force")))
        if sub == "/discard" and method == "POST":
            core.discard_import(c, iid, body.get("by", ""), body.get("reason", ""))
            return {"ok": True}
    if path == "/api/intake" and method == "POST":
        return {"id": core.intake(c, body)}
    if path == "/api/settings" and method == "GET":
        return core.signature(c)
    if path == "/api/settings" and method == "POST":
        for k in core.SIG_KEYS:
            if k in body:
                core.set_setting(c, k, str(body[k] or "").strip())
        return core.signature(c)
    if path == "/api/companies" and method == "POST":
        return {"id": core.save_company(c, body, force=bool(body.get("force")))}
    if m(r"/api/companies/(\d+)") and method == "PUT":
        return {"id": core.save_company(c, body, int(m(r"/api/companies/(\d+)").group(1)), force=bool(body.get("force")))}
    if path == "/api/companies/import-preview" and method == "POST":
        recs = core.parse_csv(body["csv"]) if "csv" in body else body.get("records", [])
        return core.import_preview(c, recs)
    if path == "/api/companies/import" and method == "POST":
        return {"ids": core.import_records(c, body.get("records", []), body.get("default_source", ""))}
    # 采购事项
    if path == "/api/inquiries" and method == "GET":
        return core.rows(c.execute(
            "SELECT i.id, i.title, i.status, i.owner, i.updated_at, i.is_synthetic, c.name AS company_name, "
            "(SELECT COUNT(*) FROM contact_logs l WHERE l.inquiry_id=i.id) AS contact_count "
            "FROM inquiries i JOIN companies c ON c.id=i.company_id ORDER BY i.updated_at DESC"))
    if path == "/api/inquiries" and method == "POST":
        return {"id": core.create_inquiry(c, body)}
    r = m(r"/api/inquiries/(\d+)(/[a-z-]+)?")
    if r:
        iid, sub = int(r.group(1)), r.group(2)
        if sub == "/workbench" and method == "POST":
            if not employee or body!={"by":employee}:raise core.UserError("不接受浏览器提供的交接字段")
            return core.send_workbench(c,iid,employee,core.workbench_config(),read_lock=LOCK)
        if sub is None and method == "GET":
            return core.inquiry_detail(c, iid)
        if sub is None and method == "PUT":
            core.update_inquiry(c, iid, body)
            return {"ok": True}
        if sub == "/messages" and method == "POST":
            return {"id": core.add_message(c, iid, body)}
        if sub == "/requirement" and method == "POST":
            core.edit_requirement(c, iid, body["field"], body["value"], body.get("by", ""))
            return {"ok": True}
        if sub == "/confirmed" and method == "POST":
            core.set_confirmed(c, iid, body["field"], body["value"], body.get("by", ""))
            return {"ok": True}
        if sub == "/documents" and method == "POST":
            return {"id": core.add_document(c, iid, body)}
    # 草稿
    if path == "/api/drafts" and method == "GET":
        return core.rows(c.execute("SELECT * FROM drafts WHERE inquiry_id IS NULL ORDER BY id DESC"))
    if path == "/api/drafts" and method == "POST":
        return {"id": core.generate_draft(c, body.get("kind"), body.get("inquiry_id"), body.get("company_id"),
                                          body.get("product_ids"), body.get("by", ""))}
    r = m(r"/api/drafts/(\d+)/(revise|status)")
    if r and method == "POST":
        did = int(r.group(1))
        if r.group(2) == "revise":
            return {"id": core.revise_draft(c, did, body.get("body"), body.get("by", ""), body.get("meta"))}
        core.set_draft_status(c, did, body.get("status"), body.get("by", ""))
        return {"ok": True}
    if path == "/api/contacts" and method == "POST":
        return {"id": core.record_contact(c, body)}
    # 待办
    if path == "/api/tasks" and method == "GET":
        return core.task_list(c, (q.get("owner") or [None])[0], (q.get("all") or ["0"])[0] != "1")
    if path == "/api/tasks" and method == "POST":
        return {"id": core.save_task(c, body)}
    if m(r"/api/tasks/(\d+)") and method == "PUT":
        return {"id": core.save_task(c, body, int(m(r"/api/tasks/(\d+)").group(1)))}
    # 汇总与备份
    if path == "/api/summary":
        g = lambda k: (q.get(k) or [None])[0]
        return core.summary(c, int(g("days") or 7), g("owner") or None, g("scope") or "真实",
                            g("start") or None, g("end") or None, g("week") == "1")
    if path == "/api/backup":
        return core.backup(c)
    if path == "/api/backups" and method == "GET":
        return {"backups": core.list_backups(DATA_DIR)[:10], "dir": os.path.join(DATA_DIR, "backups")}
    if path == "/api/backups" and method == "POST":
        return core.backup_db(c, DATA_DIR, "手动")
    if path == "/api/seed-demo" and method == "POST":
        return core.seed_demo(c)
    raise core.UserError("未知接口：" + path)


class Handler(BaseHTTPRequestHandler):
    employee = None  # Populated only by the authenticated employee gateway.

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, payload, ctype="application/json; charset=utf-8"):
        data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _local_origin(self, write):
        port = self.server.server_port
        host = (self.headers.get("Host") or "").lower()
        if self.client_address[0] != "127.0.0.1" or host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return False
        origin = self.headers.get("Origin")
        return origin == "http://" + host or (origin is None and not write)

    def _sweater_request(self, method, path):
        match = re.fullmatch(r"/api/sweater-batches(?:/(D09-[a-f0-9]{32})(?:/(run|cancel))?)?", path)
        if not match:
            return self._send(404, {"error": "批次地址无效"})
        task, action = match.groups()
        if method not in (("GET", "POST") if task is None else ("POST",) if action else ("GET",)):
            return self._send(405, {"error": "该操作不支持此请求方式"})
        write = method == "POST"
        if not self._local_origin(write):
            return self._send(403, {"error": "请从本机营销工具页面操作"})
        if write:
            if self.headers.get_content_type() != "application/json":
                return self._send(415, {"error": "需要 JSON 请求"})
            length = self.headers.get("Content-Length") or ""
            if not re.fullmatch(r"[0-9]{1,4}", length) or not 0 < int(length) <= 512:
                return self._send(400, {"error": "请求长度无效"})
            try:
                body = json.loads(self.rfile.read(int(length)))
            except (ValueError, UnicodeError):
                return self._send(400, {"error": "请求内容无效"})
            if not isinstance(body, dict) or set(body) != (set() if task else {"task_id", "employee"}):
                return self._send(400, {"error": "批次操作参数无效"})
            if not task and self.employee:
                body["employee"] = self.employee
            if not task and (body["employee"] not in sweater_batch.OPERATORS or not isinstance(body["task_id"], str)
                             or not re.fullmatch(r"D09-[a-f0-9]{32}", body["task_id"])):
                return self._send(400, {"error": "请从页面选择操作人并重新登记批次"})
        db = (Path(DATA_DIR) / "marketing.db").resolve().as_uri()
        try:
            # A collection can run while another request cancels it or reads its committed receipts.
            with closing(sqlite3.connect(db + ("?mode=rw" if write else "?mode=ro"), uri=True, timeout=10)) as conn:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys=ON")
                if not write:
                    conn.execute("PRAGMA query_only=ON")
                if task and self.employee:
                    sweater_batch.require_task_owner(conn, task, self.employee)
                if write:
                    with LOCK:
                        daily_backup()
                if not task:
                    if write:
                        result = {"task_id": sweater_batch.create_task(conn, body["task_id"], body["employee"])}
                    else:
                        result = {"tasks": sweater_batch.list_tasks(conn, self.employee)}
                elif action == "run":
                    result = sweater_batch.run(conn, task)
                elif action == "cancel":
                    result = sweater_batch.cancel(conn, task)
                else:
                    result = sweater_batch.report(conn, task)
        except PermissionError:
            return self._send(403, {"error": "该批次不可操作"})
        except core.UserError as e:
            return self._send(400, {"error": str(e)})
        except sqlite3.OperationalError:
            return self._send(503, {"error": "工作库暂不可用，请稍后查看同一批次"})
        return self._send(200, result)

    def _outreach_dispatch_tick(self, method, path):
        if self.headers.get_content_type() != "application/json":
            return self._send(415, {"error": "需要 JSON 请求"})
        sizes = self.headers.get_all("Content-Length") or []
        if (self.headers.get("Transfer-Encoding") or len(sizes) != 1
                or not re.fullmatch(r"[0-9]{1,4}", sizes[0]) or not 0 < int(sizes[0]) <= 512):
            return self._send(400, {"error": "请求长度无效"})
        length = int(sizes[0])
        raw = self.rfile.read(length)
        if len(raw) != length:
            return self._send(400, {"error": "请求长度无效"})
        try:
            body = json.loads(raw.decode("utf-8"))
        except ValueError:
            return self._send(400, {"error": "JSON 格式无效"})
        db = (Path(DATA_DIR) / "marketing.db").resolve().as_uri()
        try:
            conn = sqlite3.connect(db + "?mode=rw", uri=True, timeout=10, check_same_thread=False)
            try:
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys=ON")
                result = outreach_route(conn, method, path[len("/api/outreach/"):], body, self.employee)
            finally:
                conn.close()
        except core.UserError as e:
            return self._send(400, {"error": str(e)})
        except PermissionError:
            return self._send(403, {"error": "无权查看或操作该记录"})
        except sqlite3.OperationalError:
            return self._send(503, {"error": "工作库暂不可用，请稍后重试"})
        return self._send(200, result)

    def _handle(self, method):
        u = urlparse(self.path)
        if u.path.startswith("/api/outreach/") and not self._local_origin(method != "GET"):
            return self._send(403, {"error": "请从营销工具页面操作"})
        if self.employee and not self._local_origin(method in ("POST", "PUT")):
            return self._send(403, {"error": "请从已登录的营销工作台操作"})
        # HTTP 入口使用独立工作库，保留旧的非 HTTP 调用方注入连接的方式。
        if method == "POST" and u.path == "/api/outreach/dispatch-tick" and isinstance(self, Handler):
            try:
                return self._outreach_dispatch_tick(method, u.path)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
            except Exception:
                log("邮件调度请求处理异常，请刷新队列核对状态")
                return self._send(500, {"error": "邮件调度未完成，请刷新队列核对状态"})
        if u.path == "/api/sweater-batches" or u.path.startswith("/api/sweater-batches/"):
            try:
                return self._sweater_request(method, u.path)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
            except Exception:
                log("八款留档请求处理异常，请按原任务号核对回执")
                return self._send(500, {"error": "批次处理未完成，请刷新原任务回执"})
        if self.employee:
            if u.path == "/api/llm" and method == "GET":
                return self._send(200, {"source":"local","rules_only":True,"online":False,"models":[],
                                        "hidden_cloud":[],"enabled":False,"model":"","host":""})
            if u.path in ("/api/llm", "/api/fetch-url"):
                return self._send(403, {"error": "员工入口使用本地规则及登记产品留档"})
            imp_path = re.fullmatch(r"/api/imports/([0-9]{1,18})(?:/[a-z]+)?", u.path)
            if imp_path:
                with LOCK:
                    available = sweater_batch.employee_can_read_candidate(CONN, int(imp_path[1]), self.employee)
                if not available:
                    return self._send(403, {"error": "该候选不可操作"})
        legacy_change = re.fullmatch(r"/api/imports/([0-9]{1,18})/(confirm|discard|parse)", u.path)
        if legacy_change:
            if method != "POST":
                return self._send(405, {"error": "候选处置需要 POST"})
            if not self._local_origin(True):
                with LOCK:
                    managed = CONN.execute("SELECT 1 FROM imports WHERE id=? AND created_by=?",
                                           (int(legacy_change[1]), SWEATER_ACTOR)).fetchone()
                if managed:
                    return self._send(403, {"error": "请从本机业务员页面核对登记候选"})
        if not u.path.startswith("/api/"):
            name = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
            fp = os.path.normpath(os.path.join(STATIC, name))
            if not fp.startswith(STATIC) or not os.path.isfile(fp):
                return self._send(404, {"error": "not found"})
            ctype = {"html": "text/html", "js": "application/javascript", "css": "text/css"}.get(fp.rsplit(".", 1)[-1], "text/plain")
            with open(fp, "rb") as f:
                return self._send(200, f.read(), ctype + "; charset=utf-8")
        if u.path == "/api/meta" and method == "GET":
            data = meta()
            if self.employee:
                data["current_employee"] = self.employee
                config=core.workbench_config()
                data["workbench_enabled"]=bool(config and self.employee in config['employees'])
            return self._send(200, data)
        body = {}
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            try:
                body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            except ValueError:
                return self._send(400, {"error": "JSON 格式无效"})
        if self.employee and method in ("POST", "PUT"):
            if not isinstance(body, dict):
                return self._send(400, {"error": "请求内容无效"})
            body["by"] = self.employee
            if u.path == "/api/contacts":
                body["recorded_by"] = self.employee
            if re.fullmatch(r"/api/inquiries/[0-9]+/documents", u.path):
                body["confirmed_by"] = self.employee
            if u.path == "/api/web-notes":
                body["created_by"] = self.employee
            elif re.fullmatch(r"/api/web-notes/[0-9]+", u.path):
                body.pop("created_by", None)
        try:
            if u.path == "/api/fetch-url" and method == "POST":  # 抓网页走网络，不占数据库锁
                try:
                    text, title = llm.fetch_url(body.get("url"))
                    return self._send(200, {"text": text, "title": title})
                except llm.FetchError as e:
                    return self._send(400, {"error": str(e), "blocked": True})
            pm = re.fullmatch(r"/api/imports/(\d+)/parse", u.path)
            if pm and method == "POST":  # 调模型可能要几十秒，期间不锁住其他操作
                iid = int(pm.group(1))
                with LOCK:
                    daily_backup()
                    imp, model, enabled = core.parse_prepare(CONN, iid)
                res = core.parse_run(imp, model, enabled, not self.employee and body.get("use_llm", True))
                with LOCK:
                    return self._send(200, core.parse_save(CONN, iid, *res))
            if method=="POST" and re.fullmatch(r"/api/inquiries/[0-9]+/workbench",u.path):
                try:
                    receipt=route(method,u.path,{},body,self.employee)
                except core.UserError:raise
                except Exception:raise core.UserError("交接未确认，请核实后重试") from None
                return self._send(200,receipt)
            with LOCK:
                daily_backup()
                self._send(200, route(method, u.path, parse_qs(u.query), body, self.employee))
        except PermissionError:
            self._send(403, {"error": "无权查看或操作该记录"})
        except core.DuplicateWarning as e:
            self._send(409, {"error": "可能与已有公司重复，请先核对", "duplicates": e.candidates})
        except core.UserError as e:
            self._send(400, {"error": str(e)})
        except Exception as e:  # 不丢原文：所有写入都在事务内，失败即回滚；错误记入异常记录
            core.log_error(CONN, "内部错误", "%s %s：%s" % (method, u.path, e))
            self._send(500, {"error": "内部错误：%s（已记入异常记录）" % e})

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")


class Server(ThreadingHTTPServer):
    # Windows 上 SO_REUSEADDR 允许两个程序同占一个端口，这里关掉
    allow_reuse_address = os.name != "nt"
    daemon_threads = True


def log(msg):
    """同时输出到窗口和 data\\server_log.txt，启动失败时可回查原因。"""
    print(msg)
    try:
        with open(os.path.join(DATA_DIR, "server_log.txt"), "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (core.now(), msg))
    except OSError:
        pass


def running_version(url):
    """端口上已在运行的本工具版本；没有运行返回 None，旧版 v1 返回 "v1"。"""
    from urllib.request import urlopen
    try:
        with urlopen(url + "api/meta", timeout=2) as r:
            m = json.loads(r.read().decode("utf-8"))
            return m.get("version", "v1") if "owners" in m else None
    except Exception:
        return None


def port_of(url):
    return int(url.rstrip("/").rsplit(":", 1)[1])


def close_old_version(port):
    """Windows：找到占用端口的旧版进程并结束它。SQLite 写入都已落盘，结束进程不丢数据。"""
    import subprocess
    import time
    try:
        out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True, timeout=15).stdout
    except Exception as e:
        log("查端口失败：%s" % e)
        return False
    pids = {ln.split()[-1] for ln in out.splitlines()
            if ("127.0.0.1:%d " % port) in (ln + " ") and "LISTENING" in ln}
    for pid in pids:
        subprocess.run(["taskkill", "/PID", pid, "/T", "/F"], capture_output=True, text=True, timeout=15)
    for _ in range(20):
        time.sleep(0.5)
        if running_version("http://127.0.0.1:%d/" % port) is None:
            return True
    return False


def already_running(url):
    """端口上已有本工具在运行时返回 True（同版本就直接打开它；旧版则提示先关掉旧版）。"""
    v = running_version(url)
    if v is None:
        return False
    if v != core.VERSION:
        log("端口上运行的是旧版（%s）。两个版本用同一个网址，不能同时开。" % v)
        if "--no-browser" in sys.argv or os.name != "nt":
            return True
        ans = input("输入 Y 关闭旧版并启动本版（旧版数据已自动保存，不会丢）；直接回车退出：").strip().lower()
        if ans != "y":
            return True
        if not close_old_version(port_of(url)):
            log("没能自动关闭旧版，请手动关掉旧版的黑色窗口后再双击 启动.bat。")
            input("按回车键退出…")
            return True
        log("旧版已关闭，正在启动本版…")
        return False
    log("工具已经在运行，直接打开：%s" % url)
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    return True


def main():
    global CONN
    os.makedirs(DATA_DIR, exist_ok=True)
    port = int(os.environ.get("PORT", "8765"))
    url = "http://127.0.0.1:%d/" % port
    log("Python %s（%s）" % (sys.version.split()[0], sys.executable))
    if already_running(url):
        return
    try:
        srv = Server(("127.0.0.1", port), Handler)
    except OSError as e:
        if already_running(url):
            return
        log("端口 %d 被其他程序占用，无法启动：%s" % (port, e))
        return
    CONN = core.connect(os.path.join(DATA_DIR, "marketing.db"))
    daily_backup()
    log("外贸营销工具 %s 已启动：%s" % (core.VERSION, url))
    print("数据文件：%s" % os.path.join(DATA_DIR, "marketing.db"))
    print("使用期间请不要关闭此窗口；关闭即停止。")
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def restore_interactive():
    """恢复备份（须先关闭工具）。列出最近的备份，按编号选择；恢复前当前数据库另存一份。"""
    os.makedirs(DATA_DIR, exist_ok=True)
    port = int(os.environ.get("PORT", "8765"))
    if running_version("http://127.0.0.1:%d/" % port):
        print("工具还在运行。请先关闭“启动.bat”的黑色窗口，再运行恢复。")
        return
    bs = core.list_backups(DATA_DIR)[:15]
    if not bs:
        print("没有找到备份（data\\backups 为空）。")
        return
    print("最近的备份（新的在前）：")
    for i, b in enumerate(bs, 1):
        print("  %2d. %s  (%d KB)" % (i, b["name"], b["size"] // 1024))
    ans = input("输入要恢复的编号（直接回车取消）：").strip()
    if not ans:
        print("已取消，数据没有改动。")
        return
    try:
        b = bs[int(ans) - 1]
    except (ValueError, IndexError):
        print("编号不对，已取消，数据没有改动。")
        return
    if input("确认用 %s 覆盖当前数据？输入 Y 确认：" % b["name"]).strip().lower() != "y":
        print("已取消，数据没有改动。")
        return
    r = core.restore_db(DATA_DIR, b["name"])
    log("已恢复备份 %s；恢复前的数据另存为 %s" % (b["name"], r["previous_saved_as"]))
    print("完成。现在可以双击 启动.bat，抽查几条记录是否正确。")


if __name__ == "__main__":
    if "--restore" in sys.argv:
        try:
            restore_interactive()
        except Exception:
            import traceback
            log("恢复失败：\n" + traceback.format_exc())
        sys.exit(0)
    try:
        main()
    except Exception:
        import traceback
        log("启动失败：\n" + traceback.format_exc())
