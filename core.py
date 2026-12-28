# -*- coding: utf-8 -*-
"""外贸营销工具第一版（v1.2）：数据与业务规则（只用 Python 标准库）。

原则（来自 .omx/plans 主方案）：
- 客户原文只追加不覆盖；摘要/草稿从原文派生，可定位原文位置。
- “客户希望”与“公司已确认能提供”分开；价格、交期、未核成分只列待核，不承诺。
- 普通草稿只保存与人工复制；Dot 邮件序列另行审核、调度和留痕。
- 任务完成不推进需求状态；单据新版本不覆盖旧版本。
- 公开导出只读产品表，并且只输出已核实的事实；输出前再扫一遍禁公开内容。
- v1.1（整合需求 V1 补差）：停止联系拦截、待办取消、联系人与买家画像、草稿收件信息与审核、
  单据准备/确认、产品事实历史、网页只读建议、断链与异常记录、合成与真实分开汇总、自动备份。
- v1.2（阿里交接包对照）：客户档案字段（阶段、跟进状态+子标签、意向、品类、来源类型、客群、钉住、回收站）、
  跟进小记、负责人流转记录、黑名单提示、自定义品类、产品网站链接；粘贴导入（阿里/独立站/邮件），
  可用本机大模型解析，结果一律“AI 建议·待核”，人工确认后才入库；独立站导入口预留。
"""
import json
import os
import re
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
import candidate_versions
from product_source_differences import product_source_differences

TZ = timezone(timedelta(hours=8))

OWNERS = ["曹林娜", "曹飞", "段春明"]
FACT_STATUS = ["来源候选", "待核实", "已核实"]
COMPANY_STATUS = ["未核查", "适合跟进", "不适合/停止联系"]
STOPPED = "不适合/停止联系"
INQUIRY_STATUS = ["待补资料", "需求已核实", "报价沟通", "样品推进", "交易跟进", "结束"]
TASK_STATUS = ["待处理", "进行中", "等待", "完成", "失败", "取消"]
TASK_CLOSED = ("完成", "取消")
DRAFT_KINDS = ["追问", "回复", "开发信", "产品介绍"]
OUTBOUND_KINDS = ("追问", "回复", "开发信")
DRAFT_STATUS = ["待审", "需修改", "可使用", "停用"]
DRAFT_STATUS_OLD = {"草稿": "待审", "已核准": "可使用", "已退回": "需修改", "已停止": "停用"}
DOC_KINDS = ["报价", "样品"]
DOC_STAGES = ["准备单", "已确认"]
CATEGORIES = ["成人", "儿童", "婴儿"]
LANGUAGES = ["英语", "中文", "其他"]
WEB_ENV = ["正式站", "预览/测试站", "其他网页", "文件"]
WEB_PRIORITY = ["高", "中", "低"]
WEB_STATUS = ["事实待核", "待确认", "已另行处理", "不处理"]
SCOPES = ["真实", "合成", "全部"]
VERSION = "v1.2"

# v1.2 客户档案（选项值照抄阿里国际站客户通，便于和独立站共用一套字段）
CUSTOMER_STAGES = ["未标记", "询盘客户", "样单客户", "成交客户", "复购客户"]
FOLLOW_STATUS = ["洽谈中", "未成交", "跟单中", "售后"]
FOLLOW_TAGS = ["询盘未回复", "报价未回复", "多次跟进未回复", "待报价", "已发产品目录", "价格谈判中", "待推荐产品",
               "待确认图纸", "待寄样", "已寄样未下单", "待验厂", "已验厂待下单"]
INTENTS = ["未设置", "低", "中", "高"]
SOURCE_TYPES = ["独立站表单", "邮件", "阿里询盘", "阿里TM", "阿里RFQ", "阿里客户列表", "名片", "展会", "人工搜索", "其他"]
BUSINESS_TYPES = ["品牌商", "批发商", "线下零售商", "电商卖家", "贸易公司", "其他"]
IMPORT_KINDS = ["客户", "产品", "询盘"]
IMPORT_SOURCES = ["阿里国际站", "独立站", "邮件", "其他"]
IMPORT_STATUS = ["待核", "已入库", "放弃"]
BLACK_KINDS = ["邮箱", "域名", "国家/地区"]
FLAGS = ["", "红", "绿", "蓝"]

PENDING = "待补"

SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
  id INTEGER PRIMARY KEY,
  code TEXT, name TEXT NOT NULL, category TEXT,
  material TEXT, material_basis TEXT, material_status TEXT DEFAULT '待核实',
  moq TEXT, moq_status TEXT DEFAULT '待核实',
  sample_terms TEXT, sample_status TEXT DEFAULT '待核实',
  lead_time TEXT, lead_status TEXT DEFAULT '待核实',
  sizes TEXT, sizes_status TEXT DEFAULT '待核实', measurements TEXT,
  moq_custom TEXT, moq_custom_status TEXT DEFAULT '待核实',
  customization TEXT,
  asset_refs TEXT, asset_license_status TEXT DEFAULT '待核实',
  source_ref TEXT, source_version TEXT, conflicts TEXT,
  verified_by TEXT, verified_at TEXT, notes TEXT,
  is_synthetic INTEGER DEFAULT 0,
  created_at TEXT, updated_at TEXT,
  site_url TEXT, ali_url TEXT, description TEXT
);
CREATE TABLE IF NOT EXISTS companies (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL, website TEXT, website_norm TEXT,
  region TEXT, buyer_type TEXT, contact_channel TEXT, contact_norm TEXT,
  source TEXT, checked_at TEXT, match_reason TEXT, owner TEXT, profile_id INTEGER,
  status TEXT DEFAULT '未核查', notes TEXT,
  is_synthetic INTEGER DEFAULT 0,
  created_at TEXT, updated_at TEXT,
  stage TEXT DEFAULT '未标记', follow_status TEXT, follow_tags TEXT DEFAULT '[]', intent TEXT DEFAULT '未设置',
  categories TEXT, source_type TEXT, groups_text TEXT, pinned INTEGER DEFAULT 0, trashed INTEGER DEFAULT 0,
  last_note_at TEXT,
  dot_lead_id TEXT, email_grade TEXT, product_lines TEXT, comm_language TEXT,
  timezone_hint TEXT, evidence_summary TEXT
);
CREATE TABLE IF NOT EXISTS inquiries (
  id INTEGER PRIMARY KEY,
  company_id INTEGER NOT NULL REFERENCES companies(id),
  title TEXT, owner TEXT, status TEXT DEFAULT '待补资料',
  product_ids TEXT DEFAULT '[]',
  req_json TEXT DEFAULT '{}',
  confirmed_json TEXT DEFAULT '{}',
  summary_checked INTEGER DEFAULT 0,
  is_synthetic INTEGER DEFAULT 0,
  created_at TEXT, updated_at TEXT,
  source_type TEXT, flag TEXT DEFAULT '', is_spam INTEGER DEFAULT 0, import_id INTEGER
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY,
  inquiry_id INTEGER NOT NULL REFERENCES inquiries(id),
  direction TEXT DEFAULT '客户来信', channel TEXT, received_at TEXT,
  raw_text TEXT NOT NULL, created_at TEXT
);
CREATE TABLE IF NOT EXISTS drafts (
  id INTEGER PRIMARY KEY,
  inquiry_id INTEGER, company_id INTEGER, product_ids TEXT DEFAULT '[]',
  kind TEXT, version INTEGER DEFAULT 1, parent_id INTEGER,
  body TEXT, internal_checks TEXT DEFAULT '[]',
  status TEXT DEFAULT '待审', needs_recheck INTEGER DEFAULT 0, recheck_reason TEXT,
  recipient_contact_id INTEGER, recipient_text TEXT, subject TEXT, language TEXT DEFAULT '英语',
  attachments TEXT, fact_versions TEXT DEFAULT '{}', reviewed_by TEXT, reviewed_at TEXT,
  based_on_message_id INTEGER, created_by TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS contact_logs (
  id INTEGER PRIMARY KEY,
  inquiry_id INTEGER, company_id INTEGER, draft_id INTEGER, person_id INTEGER,
  channel TEXT, contacted_at TEXT, result TEXT, result_basis TEXT, recorded_by TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY,
  inquiry_id INTEGER, company_id INTEGER,
  action TEXT NOT NULL, owner TEXT, due_date TEXT,
  status TEXT DEFAULT '待处理', result TEXT, reason TEXT, done_at TEXT,
  created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY,
  inquiry_id INTEGER NOT NULL, kind TEXT, private_ref TEXT NOT NULL,
  version TEXT, doc_date TEXT, customer_feedback TEXT,
  stage TEXT DEFAULT '准备单', confirmed_by TEXT, blockers TEXT,
  is_current INTEGER DEFAULT 1, supersedes_id INTEGER, created_at TEXT
);
CREATE TABLE IF NOT EXISTS people (
  id INTEGER PRIMARY KEY,
  company_id INTEGER NOT NULL REFERENCES companies(id),
  name TEXT, title TEXT, channel TEXT, channel_norm TEXT, source TEXT, checked_at TEXT,
  stopped INTEGER DEFAULT 0, notes TEXT, is_synthetic INTEGER DEFAULT 0,
  created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS email_campaigns (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, batch_code TEXT, status TEXT DEFAULT 'active',
  daily_limit INTEGER DEFAULT 30, domain_cooldown_days INTEGER DEFAULT 14,
  created_by TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS email_sequences (
  id INTEGER PRIMARY KEY, campaign_id INTEGER REFERENCES email_campaigns(id),
  company_id INTEGER NOT NULL REFERENCES companies(id), person_id INTEGER REFERENCES people(id),
  recipient_email TEXT NOT NULL, recipient_domain TEXT NOT NULL, language TEXT DEFAULT 'EN',
  timezone_name TEXT DEFAULT 'America/New_York', status TEXT DEFAULT 'draft', stop_reason TEXT,
  created_by TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS email_dispatch_queue (
  id INTEGER PRIMARY KEY, sequence_id INTEGER NOT NULL REFERENCES email_sequences(id),
  draft_id INTEGER NOT NULL REFERENCES drafts(id), round_no INTEGER NOT NULL,
  scheduled_at_utc TEXT, local_window_label TEXT, status TEXT DEFAULT 'draft',
  attempt_count INTEGER DEFAULT 0, provider_msg_id TEXT, last_error TEXT, sent_at TEXT,
  idempotency_key TEXT UNIQUE NOT NULL, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS email_events (
  id INTEGER PRIMARY KEY, sequence_id INTEGER REFERENCES email_sequences(id),
  queue_id INTEGER REFERENCES email_dispatch_queue(id), company_id INTEGER REFERENCES companies(id),
  event_type TEXT NOT NULL, detail TEXT, actor TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS buyer_profiles (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL, products_focus TEXT, market TEXT, buyer_type TEXT,
  sample_sites TEXT, match_rules TEXT, exclude_rules TEXT, notes TEXT,
  is_synthetic INTEGER DEFAULT 0, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS product_history (
  id INTEGER PRIMARY KEY,
  product_id INTEGER NOT NULL, field TEXT, old_value TEXT, new_value TEXT, changed_by TEXT, changed_at TEXT
);
CREATE TABLE IF NOT EXISTS web_notes (
  id INTEGER PRIMARY KEY,
  page TEXT NOT NULL, environment TEXT, read_at TEXT, page_version TEXT, product_id INTEGER,
  issue TEXT NOT NULL, impact TEXT, suggestion TEXT, priority TEXT DEFAULT '中', status TEXT DEFAULT '事实待核',
  created_by TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS follow_notes (
  id INTEGER PRIMARY KEY,
  company_id INTEGER NOT NULL, inquiry_id INTEGER, status TEXT, tags TEXT DEFAULT '[]', text TEXT,
  created_by TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS owner_log (
  id INTEGER PRIMARY KEY,
  company_id INTEGER, inquiry_id INTEGER, from_owner TEXT, to_owner TEXT, reason TEXT, changed_by TEXT, changed_at TEXT
);
CREATE TABLE IF NOT EXISTS blacklist (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL, value TEXT NOT NULL, reason TEXT, created_by TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS purchase_categories (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, created_at TEXT
);
CREATE TABLE IF NOT EXISTS imports (
  id INTEGER PRIMARY KEY,
  kind TEXT NOT NULL, source TEXT, source_type TEXT, page_url TEXT, raw_text TEXT NOT NULL, payload_json TEXT,
  result_json TEXT, parsed_by TEXT, parse_note TEXT, status TEXT DEFAULT '待核',
  target_type TEXT, target_id INTEGER, created_by TEXT, created_at TEXT, confirmed_by TEXT, confirmed_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS error_log (
  id INTEGER PRIMARY KEY,
  kind TEXT, detail TEXT, related TEXT, created_at TEXT
);
"""

# 旧库升级：只加列，不删列（v1 → v1.1）
MIGRATIONS = {
    "products": [("sizes_status", "TEXT DEFAULT '待核实'"), ("measurements", "TEXT"), ("moq_custom", "TEXT"),
                 ("moq_custom_status", "TEXT DEFAULT '待核实'")],
    "companies": [("profile_id", "INTEGER"), ("dot_lead_id", "TEXT"), ("email_grade", "TEXT"),
                  ("product_lines", "TEXT"), ("comm_language", "TEXT"), ("timezone_hint", "TEXT"),
                  ("evidence_summary", "TEXT")],
    "drafts": [("recipient_contact_id", "INTEGER"), ("recipient_text", "TEXT"), ("subject", "TEXT"),
               ("language", "TEXT DEFAULT '英语'"), ("attachments", "TEXT"), ("fact_versions", "TEXT DEFAULT '{}'"),
               ("reviewed_by", "TEXT"), ("reviewed_at", "TEXT")],
    "contact_logs": [("person_id", "INTEGER"), ("result_basis", "TEXT")],
    "documents": [("stage", "TEXT DEFAULT '准备单'"), ("confirmed_by", "TEXT"), ("blockers", "TEXT")],
}
# v1.1 → v1.2：同样只加列
for _t, _cols in {
    "companies": [("stage", "TEXT DEFAULT '未标记'"), ("follow_status", "TEXT"), ("follow_tags", "TEXT DEFAULT '[]'"),
                  ("intent", "TEXT DEFAULT '未设置'"), ("categories", "TEXT"), ("source_type", "TEXT"),
                  ("groups_text", "TEXT"), ("pinned", "INTEGER DEFAULT 0"), ("trashed", "INTEGER DEFAULT 0"),
                  ("last_note_at", "TEXT")],
    "inquiries": [("source_type", "TEXT"), ("flag", "TEXT DEFAULT ''"), ("is_spam", "INTEGER DEFAULT 0"),
                  ("import_id", "INTEGER")],
    "products": [("site_url", "TEXT"), ("ali_url", "TEXT"), ("description", "TEXT")],
}.items():
    MIGRATIONS.setdefault(_t, []).extend(_cols)


def now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def connect(path):
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    _migrate(conn)
    return conn


def _migrate(conn):
    """新库直接建表；v1 旧库补列（只加不删），旧草稿状态改成新名称。"""
    for table, cols in MIGRATIONS.items():
        have = {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table)}
        if not have:
            continue  # 新库：下面的建表语句会带上这些列
        for name, typ in cols:
            if name not in have:
                conn.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, name, typ))
    conn.executescript(SCHEMA)
    with conn:
        for old, new in DRAFT_STATUS_OLD.items():
            conn.execute("UPDATE drafts SET status=? WHERE status=?", (new, old))


def log_error(conn, kind, detail, related=""):
    """异常记录：失败、断链、拦截都留痕，不伪造成功。"""
    try:
        with conn:
            conn.execute("INSERT INTO error_log (kind, detail, related, created_at) VALUES (?,?,?,?)",
                         (kind, str(detail)[:2000], str(related or ""), now()))
    except sqlite3.Error:
        pass


def rows(cur):
    return [dict(r) for r in cur.fetchall()]


def one(conn, sql, args=()):
    r = conn.execute(sql, args).fetchone()
    return dict(r) if r else None


class UserError(Exception):
    """可展示给业务员的错误。"""


class DuplicateWarning(Exception):
    def __init__(self, candidates):
        super().__init__("可能重复")
        self.candidates = candidates


def _pick(data, fields):
    return {k: data.get(k) for k in fields if k in data}


def _insert(conn, table, data):
    keys = list(data)
    sql = "INSERT INTO %s (%s) VALUES (%s)" % (table, ",".join(keys), ",".join("?" * len(keys)))
    cur = conn.execute(sql, [data[k] for k in keys])
    return cur.lastrowid


def _update(conn, table, rid, data):
    if not data:
        return
    sql = "UPDATE %s SET %s WHERE id=?" % (table, ",".join("%s=?" % k for k in data))
    conn.execute(sql, list(data.values()) + [rid])


# ---------------------------------------------------------------- 产品资料
PRODUCT_FIELDS = ["code", "name", "category", "material", "material_basis", "material_status",
                  "moq", "moq_status", "moq_custom", "moq_custom_status",
                  "sample_terms", "sample_status", "lead_time", "lead_status",
                  "sizes", "sizes_status", "measurements", "customization", "asset_refs", "asset_license_status",
                  "source_ref", "source_version", "conflicts", "verified_by", "verified_at", "notes", "is_synthetic",
                  "site_url", "ali_url", "description"]
# 普通 MOQ 与定制 MOQ 分开记、分开核实，不互相替代
FACT_PAIRS = [("material", "material_status"), ("moq", "moq_status"), ("moq_custom", "moq_custom_status"),
              ("sample_terms", "sample_status"), ("lead_time", "lead_status"), ("sizes", "sizes_status")]
STATUS_FIELDS = [st for _, st in FACT_PAIRS] + ["asset_license_status"]


def save_product(conn, data, pid=None, who=""):
    d = _pick(data, PRODUCT_FIELDS)
    for st in STATUS_FIELDS:
        if st in d and d[st] not in FACT_STATUS:
            raise UserError("状态只能是：" + "、".join(FACT_STATUS))
    if pid is None:
        if not (d.get("name") or "").strip():
            raise UserError("产品名称必填")
        d["created_at"] = d["updated_at"] = now()
        with conn:
            return _insert(conn, "products", d)
    old = one(conn, "SELECT * FROM products WHERE id=?", (pid,))
    if not old:
        raise UserError("产品不存在")
    changed = [k for k in d if k in PRODUCT_FIELDS and str(d[k] or "") != str(old.get(k) or "")]
    d["updated_at"] = now()
    with conn:
        _update(conn, "products", pid, d)
        # 事实修改留历史：旧值不丢
        for k in changed:
            conn.execute("INSERT INTO product_history (product_id, field, old_value, new_value, changed_by, changed_at) "
                         "VALUES (?,?,?,?,?,?)", (pid, k, str(old.get(k) or ""), str(d[k] or ""), who, d["updated_at"]))
        fact_keys = {k for pair in FACT_PAIRS for k in pair} | {"material_basis", "name", "measurements", "customization",
                                                                "asset_refs", "asset_license_status"}
        if set(changed) & fact_keys:
            _flag_drafts_for_product(conn, pid, "产品资料已修改：" + "、".join(changed))
    return pid


def product_history(conn, pid):
    return rows(conn.execute("SELECT * FROM product_history WHERE product_id=? ORDER BY id DESC", (pid,)))


def _flag_drafts_for_product(conn, pid, reason):
    for dr in rows(conn.execute("SELECT id, product_ids FROM drafts WHERE status IN ('待审','需修改','可使用')")):
        if pid in json.loads(dr["product_ids"] or "[]"):
            # 已审为“可使用”的也退回“需修改”，不能再拿去记为已发送
            conn.execute("UPDATE drafts SET needs_recheck=1, recheck_reason=?, "
                         "status=CASE WHEN status='可使用' THEN '需修改' ELSE status END WHERE id=?", (reason, dr["id"]))


def verified(p, field):
    """只有状态为已核实且有值时才返回该事实，否则返回 None。"""
    st = dict(FACT_PAIRS)[field]
    if p.get(st) == "已核实" and (p.get(field) or "").strip():
        return p[field].strip()
    return None


# 永不进入公开输出：客户联系方式、价格、成本、工厂/供应来源、内部备注（整合需求 4.1 节）
FORBIDDEN_PATTERNS = [
    (r"[\w.+-]+@[\w-]+\.[\w.-]+", "邮箱"),
    (r"(?:USD|US\$|\$|RMB|CNY|HKD|HK\$|¥|￥|EUR|€|GBP|£|AUD|CAD)\s*\d", "价格"),
    (r"\d\s*(?:USD|RMB|CNY|HKD|元|块|美元|美金|欧元|英镑|EUR|GBP|dollars?|euros?|pounds?)", "价格"),
    (r"\d\s*/\s*(?:pc|pcs|piece|set|件|套)\b", "价格"),
    (r"(价格|报价|成本|采购价|进价|底价|单价|工厂联系|供应商|供货商|\bprice|\bcost|\bFOB\b|\bEXW\b|\bCIF\b|\bDDP\b)", "价格/成本/供应来源"),
    (r"(PRIVATE|内部备注|内部)", "内部标记"),
]


def _sensitive_tokens(conn):
    """从受限记录里取出不能公开的具体内容：客户公司名、联系人、联系方式、单据位置。"""
    names, other = set(), set()
    for r in conn.execute("SELECT name, contact_channel FROM companies"):
        names.add(r[0] or "")
        other.add(r[1] or "")
    for r in conn.execute("SELECT name, channel FROM people"):
        names.add(r[0] or "")
        other.add(r[1] or "")
    for r in conn.execute("SELECT private_ref FROM documents"):
        other.add(r[0] or "")
    # 客户名、联系人名 2 个字起就拦（如“优衣库”“Tom”）；渠道和文件位置 4 个字起
    return {t.strip() for t in names if len(t.strip()) >= 2} | {t.strip() for t in other if len(t.strip()) >= 4}


def scan_public(text, tokens):
    """返回命中原因列表；空列表表示可以公开。"""
    hits = []
    # 电话：连续的数字/空格/括号/横线中至少 9 位数字（避免把日期、尺码当成电话）
    for m in re.finditer(r"\+?[\d][\d\s()-]{6,}\d", text or ""):
        g = m.group(0)
        if len(re.sub(r"\D", "", g)) >= 9 and (g.startswith("+") or re.search(r"\d{4}", g)) \
                and not re.fullmatch(r"\d{4}-\d{1,2}-\d{1,2}", g.strip()):
            hits.append("电话号码")
            break
    for pat, why in FORBIDDEN_PATTERNS:
        if re.search(pat, text or "", re.I):
            hits.append(why)
    low = (text or "").lower()
    for t in tokens:
        if t.lower() in low:
            hits.append("客户/受限记录内容")
            break
    return hits


def public_export(conn):
    """公开产品导出：只读 products 表；未核实事实一律显示待核；输出前扫描禁公开内容并拦截。"""
    out = []
    tokens = _sensitive_tokens(conn)
    blocked = []
    for p in rows(conn.execute("SELECT * FROM products ORDER BY id")):
        item = {
            "款号": p["code"] or "",
            "名称": p["name"],
            "人群": p["category"] or "",
            "成分": verified(p, "material") or "待核",
            "普通起订量": verified(p, "moq") or "按款式与项目确认",
            "定制起订量": verified(p, "moq_custom") or "按款式与项目确认",
            "样品条件": verified(p, "sample_terms") or "按款式与项目确认",
            "生产/运输时间": verified(p, "lead_time") or "按款式与项目确认",
            "尺码": verified(p, "sizes") or "按款式与项目确认",
            "可定制项": p["customization"] or "",
            "素材": (p["asset_refs"] or "") if p["asset_license_status"] == "已核实" else "素材授权待核，暂不公开",
            "合成样例": bool(p["is_synthetic"]),
        }
        for k, v in list(item.items()):
            if isinstance(v, str):
                hits = scan_public(v, tokens)
                if hits:
                    item[k] = "[已拦截：疑似%s，请人工处理]" % "、".join(sorted(set(hits)))
                    blocked.append("产品#%d「%s」%s" % (p["id"], p["name"], k))
        out.append(item)
    if blocked:
        log_error(conn, "公开导出拦截", "；".join(blocked))
    return out


# ---------------------------------------------------------------- 网页只读建议（MW-02）
WEB_FIELDS = ["page", "environment", "read_at", "page_version", "product_id", "issue", "impact", "suggestion",
              "priority", "status", "created_by"]


def save_web_note(conn, data, nid=None):
    d = _pick(data, WEB_FIELDS)
    if "environment" in d and d["environment"] not in WEB_ENV:
        raise UserError("环境只能是：" + "、".join(WEB_ENV))
    if "priority" in d and d["priority"] not in WEB_PRIORITY:
        raise UserError("优先级只能是：" + "、".join(WEB_PRIORITY))
    if "status" in d and d["status"] not in WEB_STATUS:
        raise UserError("状态只能是：" + "、".join(WEB_STATUS))
    if "product_id" in d:
        d["product_id"] = int(d["product_id"]) if str(d["product_id"] or "").strip() else None
    if nid is None:
        for k, label in (("page", "页面地址或文件"), ("read_at", "读取日期"), ("issue", "具体问题/原文")):
            if not str(d.get(k) or "").strip():
                raise UserError(label + "必填")
        d["created_at"] = now()
    d["updated_at"] = now()
    with conn:
        if nid is None:
            return _insert(conn, "web_notes", d)
        _update(conn, "web_notes", nid, d)
        return nid


# ---------------------------------------------------------------- 买家线索
COMPANY_FIELDS = ["name", "website", "region", "buyer_type", "contact_channel", "source",
                  "checked_at", "match_reason", "owner", "profile_id", "status", "notes", "is_synthetic",
                  "stage", "follow_status", "follow_tags", "intent", "categories", "source_type", "groups_text",
                  "pinned", "trashed"]


def _tags_json(v):
    """子标签可传列表或逗号分隔文字；只收约定的 12 个。"""
    if isinstance(v, str):
        try:
            v = json.loads(v) if v.strip().startswith("[") else [x for x in re.split(r"[,，、]", v)]
        except ValueError:
            v = [v]
    v = [str(x).strip() for x in (v or []) if str(x).strip()]
    bad = [x for x in v if x not in FOLLOW_TAGS]
    if bad:
        raise UserError("跟进子标签不认识：%s" % "、".join(bad))
    return json.dumps(v, ensure_ascii=False)


def _check_company_enums(d):
    for k, allowed, label in (("stage", CUSTOMER_STAGES, "客户阶段"), ("intent", INTENTS, "采购意向"),
                              ("source_type", [""] + SOURCE_TYPES, "客户来源"), ("follow_status", [""] + FOLLOW_STATUS, "跟进状态")):
        if k in d and d[k] is not None and d[k] not in allowed:
            raise UserError("%s只能是：%s" % (label, "、".join(x for x in allowed if x)))
    if "follow_tags" in d:
        d["follow_tags"] = _tags_json(d["follow_tags"])
    for k in ("pinned", "trashed"):
        if k in d:
            d[k] = 1 if str(d[k]) in ("1", "true", "True") else 0


def norm_website(url):
    u = (url or "").strip().lower()
    u = re.sub(r"^[a-z]+://", "", u)
    u = re.sub(r"^www\.", "", u)
    return u.split("/")[0].split("?")[0]


def norm_contact(c):
    c = (c or "").strip().lower()
    if "@" in c:
        return c
    digits = re.sub(r"\D", "", c)
    return digits if len(digits) >= 6 else c


def find_duplicates(conn, data, exclude_id=None):
    w = norm_website(data.get("website"))
    c = norm_contact(data.get("contact_channel"))
    name = (data.get("name") or "").strip().lower()
    found = []
    people = {}
    for pr in rows(conn.execute("SELECT company_id, channel_norm FROM people WHERE channel_norm IS NOT NULL AND channel_norm<>''")):
        people.setdefault(pr["company_id"], set()).add(pr["channel_norm"])
    for r in rows(conn.execute("SELECT id,name,website,contact_channel,website_norm,contact_norm FROM companies")):
        if r["id"] == exclude_id:
            continue
        why = []
        if w and r["website_norm"] == w:
            why.append("官网相同")
        if c and (r["contact_norm"] == c or c in people.get(r["id"], ())):
            why.append("联系渠道相同")
        if name and r["name"].strip().lower() == name:
            why.append("公司名相同")
        if why:
            found.append({"id": r["id"], "name": r["name"], "website": r["website"], "reason": "、".join(why)})
    return found


def save_company(conn, data, cid=None, force=False):
    d = _pick(data, COMPANY_FIELDS)
    if "status" in d and d["status"] not in COMPANY_STATUS:
        raise UserError("线索状态只能是：" + "、".join(COMPANY_STATUS))
    _check_company_enums(d)
    old = one(conn, "SELECT * FROM companies WHERE id=?", (cid,)) if cid else None
    if cid is None and not (d.get("name") or "").strip():
        raise UserError("公司名称必填")
    if cid is None and not (d.get("source") or "").strip():
        raise UserError("来源必填（名单/网站/展会等），未知可写“待补”")
    if "profile_id" in d:
        d["profile_id"] = int(d["profile_id"]) if str(d["profile_id"] or "").strip() else None
    if not force:
        dups = find_duplicates(conn, {**(one(conn, "SELECT * FROM companies WHERE id=?", (cid,)) or {}), **d}, cid)
        if dups:
            raise DuplicateWarning(dups)
    if "website" in d:
        d["website_norm"] = norm_website(d["website"])
    if "contact_channel" in d:
        d["contact_norm"] = norm_contact(d["contact_channel"])
    d["updated_at"] = now()
    with conn:
        if cid is None:
            d["created_at"] = d["updated_at"]
            return _insert(conn, "companies", d)
        if old and "owner" in d and (d["owner"] or "") != (old["owner"] or ""):
            _insert(conn, "owner_log", {"company_id": cid, "from_owner": old["owner"] or "", "to_owner": d["owner"] or "",
                                        "reason": data.get("owner_reason") or "人工修改", "changed_by": data.get("by") or "",
                                        "changed_at": d["updated_at"]})
        _update(conn, "companies", cid, d)
        return cid


def import_preview(conn, records):
    """导入预检：每行标出是否可能与已有公司或本批其他行重复，不合并。"""
    out, seen = [], []
    for i, r in enumerate(records):
        dups = find_duplicates(conn, r)
        w, c = norm_website(r.get("website")), norm_contact(r.get("contact_channel"))
        for j, s in seen:
            if (w and w == s[0]) or (c and c == s[1]):
                dups.append({"id": None, "name": "本批第%d行" % (j + 1), "reason": "本批内官网或联系渠道相同"})
        seen.append((i, (w, c)))
        problems = [] if (r.get("name") or "").strip() else ["缺公司名"]
        if not (r.get("source") or "").strip():
            problems.append("缺来源")
        out.append({"row": i, "data": r, "duplicates": dups, "problems": problems})
    return out


def company_stopped(conn, company_id):
    c = one(conn, "SELECT status FROM companies WHERE id=?", (company_id,)) if company_id else None
    return bool(c and c["status"] == STOPPED)


def _company_of(conn, inquiry_id=None, company_id=None):
    """有采购事项时以事项所属公司为准；同时给了不一致的公司就报错。"""
    if inquiry_id:
        i = one(conn, "SELECT company_id FROM inquiries WHERE id=?", (inquiry_id,))
        if not i:
            raise UserError("采购事项不存在")
        if company_id and int(company_id) != i["company_id"]:
            raise UserError("采购事项不属于所选公司")
        return i["company_id"]
    return company_id or None


def _ensure_not_stopped(conn, inquiry_id=None, company_id=None, what="安排"):
    if company_stopped(conn, _company_of(conn, inquiry_id, company_id)):
        raise UserError("该公司已标为「%s」，不能再%s。确需恢复联系，请先把线索状态改回“适合跟进”。" % (STOPPED, what))


# 联系人（一家公司可有多个）
PEOPLE_FIELDS = ["company_id", "name", "title", "channel", "source", "checked_at", "stopped", "notes", "is_synthetic"]


def save_person(conn, data, pid=None):
    d = _pick(data, PEOPLE_FIELDS)
    if pid is None:
        if not d.get("company_id") or not one(conn, "SELECT id FROM companies WHERE id=?", (d["company_id"],)):
            raise UserError("请先选择公司")
        if not ((d.get("name") or "").strip() or (d.get("channel") or "").strip()):
            raise UserError("联系人姓名或联系渠道至少填一项；不知道的留空，不要猜")
        if not (d.get("source") or "").strip():
            raise UserError("联系人来源必填（官网/名单/客户来信等）")
    if "channel" in d:
        d["channel_norm"] = norm_contact(d["channel"])
    if "stopped" in d:
        d["stopped"] = 1 if str(d["stopped"]) in ("1", "true", "True") else 0
    d["updated_at"] = now()
    with conn:
        if pid is None:
            d["created_at"] = d["updated_at"]
            return _insert(conn, "people", d)
        _update(conn, "people", pid, d)
        return pid


def people_of(conn, company_id):
    return rows(conn.execute("SELECT * FROM people WHERE company_id=? ORDER BY stopped, id", (company_id,)))


# 买家画像（供人工研究和草稿使用，不能据此自动确认客户资格）
PROFILE_FIELDS = ["name", "products_focus", "market", "buyer_type", "sample_sites", "match_rules", "exclude_rules",
                  "notes", "is_synthetic"]


def save_profile(conn, data, pid=None):
    d = _pick(data, PROFILE_FIELDS)
    if pid is None and not (d.get("name") or "").strip():
        raise UserError("画像名称必填（如：英国童装品牌 / 自有标签）")
    d["updated_at"] = now()
    with conn:
        if pid is None:
            d["created_at"] = d["updated_at"]
            return _insert(conn, "buyer_profiles", d)
        _update(conn, "buyer_profiles", pid, d)
        return pid


def import_records(conn, records, default_source=""):
    """导入名单：每行必须有来源（可用本批统一来源补）；联系人列另建联系人记录。不合并重复。"""
    ids = []
    for r in records:
        r = dict(r)
        if not (r.get("source") or "").strip():
            if not (default_source or "").strip():
                raise UserError("「%s」缺来源：请在表里补来源列，或填写本批统一来源" % (r.get("name") or "未命名"))
            r["source"] = default_source.strip()
        pname, ptitle = r.pop("person_name", ""), r.pop("person_title", "")
        cid = save_company(conn, r, force=True)
        if (pname or "").strip():
            save_person(conn, {"company_id": cid, "name": pname, "title": ptitle, "source": r["source"],
                               "checked_at": r.get("checked_at") or ""})
        ids.append(cid)
    return ids


def parse_csv(text):
    import csv
    import io
    alias = {"公司": "name", "公司名称": "name", "name": "name", "官网": "website", "website": "website",
             "地区": "region", "国家": "region", "region": "region", "采购商类型": "buyer_type", "类型": "buyer_type",
             "联系方式": "contact_channel", "邮箱": "contact_channel", "联系渠道": "contact_channel",
             "来源": "source", "source": "source", "核查日期": "checked_at", "匹配依据": "match_reason",
             "匹配理由": "match_reason", "负责人": "owner", "备注": "notes",
             "联系人": "person_name", "联系人姓名": "person_name", "职位": "person_title", "岗位": "person_title"}
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
    recs = []
    for row in reader:
        rec = {}
        for k, v in row.items():
            key = alias.get((k or "").strip(), alias.get((k or "").strip().lower()))
            if key and v is not None:
                rec[key] = v.strip()
        if any(rec.values()):
            recs.append(rec)
    return recs


# ---------------------------------------------------------------- 需求提取（本地规则，非外部 AI）
MONTHS = {"january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4,
          "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8, "september": 9,
          "sep": 9, "sept": 9, "october": 10, "oct": 10, "november": 11, "nov": 11, "december": 12, "dec": 12}

RULES = [
    ("产品方向", [(r"(儿童|童装|kids?|children'?s?|child)", "儿童"), (r"(婴儿|宝宝|baby|babies|infant|newborn)", "婴儿"),
               (r"(成人|女士|男士|adults?|women'?s|men'?s|ladies)", "成人")]),
    ("成分", [(r"(纯棉|全棉|100\s*%\s*cotton|pure cotton)", "纯棉（客户要求）"), (r"(纯羊绒|100\s*%\s*cashmere|pure cashmere)", "纯羊绒（客户要求）"),
            (r"(羊绒|cashmere)", "羊绒"), (r"(美利奴|merino)", "美利奴羊毛"), (r"(羊毛|wool)", "羊毛"),
            (r"(棉|cotton)", "棉"), (r"(腈纶|acrylic)", "腈纶"), (r"(混纺|blend)", "混纺")]),
    ("定制要求", [(r"(自己的标签|自有标签|own label|private label|our label|own brand)", "自有标签"),
              (r"(logo)", "Logo"), (r"(包装|packaging|hang ?tag|吊牌)", "包装/吊牌"), (r"(刺绣|embroider\w*)", "刺绣"),
              (r"(提花|jacquard)", "提花")]),
    ("目标市场/目的地", [(r"(伦敦|London)", "伦敦（收货地，不等于客户注册地）"), (r"(英国|\bUK\b|United Kingdom|Britain)", "英国"), (r"(美国|\bUSA?\b|United States)", "美国"),
                  (r"(德国|Germany)", "德国"), (r"(法国|France)", "法国"), (r"(澳大利亚|Australia)", "澳大利亚"),
                  (r"(加拿大|Canada)", "加拿大"), (r"(日本|Japan)", "日本"), (r"(欧洲|\bEU\b|Europe)", "欧洲")]),
    ("颜色", [(r"(颜色|colou?rs?)", "提到颜色")]),
    ("尺码", [(r"(尺码|size chart|sizes?\b|\b(?:XS|S|M|L|XL|XXL)(?:\s*[/,-]\s*(?:XS|S|M|L|XL|XXL))+\b|\d+\s*-\s*\d+\s*(?:M|Y|months|years)\b)", "提到尺码")]),
]
ASKS = [
    (r"(价格|报价|price|quot\w*|cost|FOB|EXW|CIF)", "价格/报价：由业务员核实，草稿不写数字"),
    (r"(交期|收货|交货|delivery|lead ?time|ship\w*|receive|arrive)", "交期/到货：核生产与运输可行时间，草稿不承诺"),
    (r"(样品|打样|samples?)", "样品：核样品条件与费用"),
    (r"(MOQ|起订|minimum)", "起订量：核该款/定制项的 MOQ"),
]
REQUIRED = ["款式", "成分", "尺码表", "颜色", "各尺码数量", "标签/包装要求", "目的地", "具体日期与年份"]


def _entry(value, m, msg_id, offset=0):
    return {"value": value, "msg_id": msg_id, "start": m.start() + offset, "end": m.end() + offset,
            "excerpt": m.group(0), "source": "原文提取", "at": now()}


def _en_month(text):
    pat = r"\b(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\b\.?(?:\s+(\d{1,2})(?!\d))?(?:(?:st|nd|rd|th)?,?\s*(20\d\d))?"
    for m in re.finditer(pat, text, re.I):
        # 英文 may 常作情态动词：没有日或年份时不当作月份
        if m.group(1).lower() == "may" and not (m.group(2) or m.group(3)):
            continue
        return m
    return None


def extract(text, msg_id=None):
    """从客户原文提取“客户希望”的要求及原文位置。不推断未写明的内容。"""
    found = {}
    for field, pats in RULES:
        for pat, val in pats:
            m = re.search(pat, text, re.I)
            if m:
                found.setdefault(field, _entry(val, m, msg_id))
                break
    m = re.search(r"(?:约|大约|大概|about|around|approx\.?|~)?\s*(\d[\d,]*)\s*(pcs|pieces|pc|件|units|套|sets|dozens?|打)",
                  text, re.I)
    if m:
        approx = bool(re.match(r"\s*(约|大约|大概|about|around|approx|~)", m.group(0), re.I))
        found["数量"] = _entry("%s%s %s" % ("约 " if approx else "", m.group(1).replace(",", ""), m.group(2)), m, msg_id)
    # 日期：月份没有年份时明确标出，不猜年份
    m = (re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月(?:\s*(\d{1,2})\s*[日号])?", text)
         or re.search(r"(\d{1,2})\s*月(?:份)?(?:\s*(\d{1,2})\s*[日号])?", text)
         or _en_month(text))
    if m:
        g = m.groups()
        if m.re.pattern.startswith(r"(\d{4})"):
            val = "%s年%s月%s" % (g[0], g[1], (g[2] + "日") if g[2] else "（具体日未给）")
        elif m.re.pattern.startswith(r"(\d{1,2})"):
            val = "%s月%s（客户未给年份）" % (g[0], (g[1] + "日") if g[1] else "")
        else:
            mon = MONTHS[g[0].lower()]
            val = "%s%d月%s" % ((g[2] + "年") if g[2] else "", mon, (g[1] + "日") if g[1] else "")
            if not g[2]:
                val += "（客户未给年份）"
            elif not g[1]:
                val += "（具体日未给）"
        found["目标日期"] = _entry(val, m, msg_id)
    asks = []
    for pat, note in ASKS:
        if re.search(pat, text, re.I):
            asks.append(note)
    return found, asks


def missing_items(req):
    have = set(req)
    miss = []
    if "款式" not in have:
        miss.append("款式")
    if "成分" not in have:
        miss.append("成分")
    if "尺码" not in have:
        miss.append("尺码表")
    if "颜色" not in have:
        miss.append("颜色")
    if "各尺码数量" not in have:
        miss.append("各尺码数量" if "数量" in have else "数量及单位、各尺码数量")
    if "定制要求" not in have or req["定制要求"][-1]["value"] == "自有标签":
        miss.append("标签/包装要求（具体规格）")
    if "目标市场/目的地" not in have:
        miss.append("目的地")
    d = req.get("目标日期")
    if not d or "未给" in d[-1]["value"]:
        miss.append("具体日期与年份")
    return miss


# ---------------------------------------------------------------- 采购事项
def create_inquiry(conn, data):
    cid = data.get("company_id")
    if not cid or not one(conn, "SELECT id FROM companies WHERE id=?", (cid,)):
        raise UserError("请先选择或新建公司")
    t = now()
    with conn:
        iid = _insert(conn, "inquiries", {
            "company_id": cid, "title": data.get("title") or "新采购事项", "owner": data.get("owner") or OWNERS[0],
            "status": "待补资料", "product_ids": json.dumps(data.get("product_ids") or []),
            "is_synthetic": 1 if data.get("is_synthetic") else 0, "created_at": t, "updated_at": t})
    if (data.get("raw_text") or "").strip():
        add_message(conn, iid, data)
    return iid


def add_message(conn, iid, data):
    """追加原文；提取结果追加到字段历史，不覆盖旧要求。"""
    text = (data.get("raw_text") or "").strip()
    if not text:
        raise UserError("原文不能为空")
    inq = one(conn, "SELECT * FROM inquiries WHERE id=?", (iid,))
    if not inq:
        raise UserError("采购事项不存在")
    with conn:
        mid = _insert(conn, "messages", {
            "inquiry_id": iid, "direction": data.get("direction") or "客户来信",
            "channel": data.get("channel") or PENDING, "received_at": data.get("received_at") or "",
            "raw_text": text, "created_at": now()})
        if (data.get("direction") or "客户来信") == "客户来信":
            found, asks = extract(text, mid)
            req = json.loads(inq["req_json"] or "{}")
            for k, e in found.items():
                req.setdefault(k, []).append(e)
            req.setdefault("_待核", [])
            for a in asks:
                if a not in req["_待核"]:
                    req["_待核"].append(a)
            conn.execute("UPDATE inquiries SET req_json=?, summary_checked=0, updated_at=? WHERE id=?",
                         (json.dumps(req, ensure_ascii=False), now(), iid))
    return mid


def edit_requirement(conn, iid, field, value, who=""):
    """人工修正理解：追加一条“人工修正”记录，原提取保留可回查。"""
    inq = one(conn, "SELECT * FROM inquiries WHERE id=?", (iid,))
    req = json.loads(inq["req_json"] or "{}")
    req.setdefault(field, []).append({"value": value, "source": "人工修正", "by": who, "at": now()})
    with conn:
        conn.execute("UPDATE inquiries SET req_json=?, updated_at=? WHERE id=?",
                     (json.dumps(req, ensure_ascii=False), now(), iid))


def set_confirmed(conn, iid, field, value, who=""):
    """公司已确认能提供的条件（与客户希望分开保存）。"""
    inq = one(conn, "SELECT * FROM inquiries WHERE id=?", (iid,))
    conf = json.loads(inq["confirmed_json"] or "{}")
    conf[field] = {"value": value, "by": who, "at": now()}
    with conn:
        conn.execute("UPDATE inquiries SET confirmed_json=?, updated_at=? WHERE id=?",
                     (json.dumps(conf, ensure_ascii=False), now(), iid))


def update_inquiry(conn, iid, data):
    d = _pick(data, ["title", "owner", "status", "summary_checked"])
    if "product_ids" in data:
        d["product_ids"] = json.dumps([int(x) for x in data["product_ids"]])
    if "status" in d and d["status"] not in INQUIRY_STATUS:
        raise UserError("需求状态只能是：" + "、".join(INQUIRY_STATUS))
    d["updated_at"] = now()
    with conn:
        _update(conn, "inquiries", iid, d)


def current_req(inq):
    req = json.loads(inq["req_json"] or "{}")
    return {k: v[-1] for k, v in req.items() if not k.startswith("_") and v}


def inquiry_detail(conn, iid):
    inq = one(conn, "SELECT * FROM inquiries WHERE id=?", (iid,))
    if not inq:
        raise UserError("采购事项不存在")
    req = json.loads(inq["req_json"] or "{}")
    inq["req"] = req
    inq["current"] = current_req(inq)
    inq["internal_checks"] = req.get("_待核", [])
    inq["missing"] = missing_items({k: v for k, v in req.items() if not k.startswith("_")})
    inq["confirmed"] = json.loads(inq["confirmed_json"] or "{}")
    inq["product_ids"] = json.loads(inq["product_ids"] or "[]")
    inq["company"] = one(conn, "SELECT * FROM companies WHERE id=?", (inq["company_id"],))
    inq["people"] = people_of(conn, inq["company_id"])
    inq["stopped"] = inq["company"]["status"] == STOPPED
    inq["messages"] = rows(conn.execute("SELECT * FROM messages WHERE inquiry_id=? ORDER BY id", (iid,)))
    inq["drafts"] = rows(conn.execute("SELECT * FROM drafts WHERE inquiry_id=? ORDER BY id DESC", (iid,)))
    inq["contacts"] = rows(conn.execute("SELECT * FROM contact_logs WHERE inquiry_id=? ORDER BY id DESC", (iid,)))
    inq["tasks"] = rows(conn.execute("SELECT * FROM tasks WHERE inquiry_id=? ORDER BY id DESC", (iid,)))
    inq["documents"] = rows(conn.execute("SELECT * FROM documents WHERE inquiry_id=? ORDER BY kind, id DESC", (iid,)))
    for d in inq["documents"]:
        d["link"] = link_status(d["private_ref"])
    inq["contacted"] = bool(inq["contacts"])
    return inq


# ---------------------------------------------------------------- 草稿
def _products(conn, ids):
    return [one(conn, "SELECT * FROM products WHERE id=?", (i,)) for i in ids if one(conn, "SELECT id FROM products WHERE id=?", (i,))]


def _link(p, prefer_ali=False):
    """推荐信里的产品链接：阿里来的客户在阿里里回复用阿里链接，其他用独立站链接；没有就不写。"""
    first, second = ("ali_url", "site_url") if prefer_ali else ("site_url", "ali_url")
    return (p.get(first) or "").strip() or ((p.get(second) or "").strip() if not prefer_ali else "")


def _prefer_ali(comp):
    return bool(comp) and (comp.get("source_type") or "").startswith("阿里")


def _product_lines(products, checks, asked_material=None, prefer_ali=False):
    lines = []
    for p in products:
        mat = verified(p, "material")
        label = p["name"] + (" (%s)" % p["code"] if p["code"] else "")
        if mat:
            lines.append("- %s: composition %s." % (label, mat))
        else:
            lines.append("- %s: we will confirm the exact fiber composition for this style." % label)
            checks.append("「%s」成分未核实：草稿不写成分承诺" % p["name"])
        url = _link(p, prefer_ali)
        if url:
            lines.append("  %s" % url)
        for f, cn in (("moq", "起订量"), ("lead_time", "交期"), ("sample_terms", "样品条件")):
            if not verified(p, f):
                checks.append("「%s」%s未核实" % (p["name"], cn))
    if asked_material and not any(verified(p, "material") for p in products):
        checks.append("客户要求%s，现有产品成分未核实：不能承诺" % asked_material)
    return lines


ASK_EN = {
    "款式": "the style(s) you are interested in (photos or reference links are welcome)",
    "成分": "the preferred fiber composition",
    "尺码表": "your size range or size chart",
    "颜色": "the colors you need",
    "各尺码数量": "the quantity per size and color",
    "数量及单位、各尺码数量": "the total quantity and the quantity per size and color",
    "标签/包装要求（具体规格）": "your label and packaging requirements (artwork, size, material)",
    "目的地": "the destination country/port",
    "具体日期与年份": "the exact target delivery date, including the year",
}


SIG_KEYS = ["sig_name", "sig_company", "sig_contact", "sig_intro"]


def signature(conn):
    return {k: get_setting(conn, k, "") for k in SIG_KEYS}


def apply_signature(conn, text, kind):
    """把草稿里的 [姓名]、[公司名称/联系方式 待补] 换成设置里的固定联系方式；固定公司介绍放在结尾前。没设置就保留占位符。"""
    s = signature(conn)
    name, comp, contact, intro = (s[k].strip() for k in SIG_KEYS)
    if name:
        text = text.replace("[姓名]", name)
    if comp or contact:
        text = text.replace("[公司名称/联系方式 待补]", "\n".join(x for x in (comp, contact) if x))
    if intro and kind in ("开发信", "产品介绍"):
        marker = "\nBest regards,"
        if marker in text:
            text = text.replace(marker, "\n%s\n%s" % (intro, marker), 1)
        else:
            text = text.rstrip() + "\n\n" + intro
    return text


def generate_draft(conn, kind, inquiry_id=None, company_id=None, product_ids=None, who=""):
    if kind not in DRAFT_KINDS:
        raise UserError("草稿类型只能是：" + "、".join(DRAFT_KINDS))
    if kind in OUTBOUND_KINDS:
        _ensure_not_stopped(conn, inquiry_id, company_id, "生成%s草稿" % kind)
    checks = []
    based_on = None
    if kind == "产品介绍":
        prods = _products(conn, product_ids or [])
        if not prods:
            raise UserError("请选择产品")
        body = []
        for p in prods:
            body.append("%s%s" % (p["name"], (" / " + p["code"]) if p["code"] else ""))
            body.append("Category: %s" % (p["category"] or "[待补]"))
            for f, en in (("material", "Composition"), ("moq", "MOQ"), ("sample_terms", "Samples"), ("lead_time", "Lead time")):
                v = verified(p, f)
                body.append("%s: %s" % (en, v if v else "Confirmed per style and project [待核，勿对外写具体数字]"))
                if not v:
                    checks.append("「%s」%s未核实" % (p["name"], en))
            v = verified(p, "sizes")
            body.append("Sizes: %s" % (v if v else "Confirmed per style and project [待核]"))
            if not v:
                checks.append("「%s」尺码未核实" % p["name"])
            v = verified(p, "moq_custom")
            if v:
                body.append("Customization MOQ: " + v)
            if p["customization"]:
                body.append("Customization: " + p["customization"])
            if (p.get("description") or "").strip():
                body.append("Description: " + p["description"].strip())
            if (p.get("site_url") or "").strip():
                body.append("Link: " + p["site_url"].strip())
            if p["asset_license_status"] != "已核实":
                checks.append("「%s」素材授权未核实：不配图发布" % p["name"])
            body.append("")
        text = "\n".join(body).strip()
        hits = scan_public(text, _sensitive_tokens(conn))
        if hits:
            checks.append("疑似含受限内容（%s）：不能用于公开发布，请先删除" % "、".join(sorted(set(hits))))
            log_error(conn, "产品介绍草稿疑似含受限内容", "、".join(sorted(set(hits))), "产品 " + ",".join(str(p["id"]) for p in prods))
        s = signature(conn)
        if s["sig_company"].strip() or s["sig_contact"].strip():  # 自家联系方式在受限内容扫描之后加，不算客户信息
            text = apply_signature(conn, text + "\n\nBest regards,\n[姓名]\n[公司名称/联系方式 待补]", kind)
        pids = [p["id"] for p in prods]
    elif kind == "开发信":
        comp = one(conn, "SELECT * FROM companies WHERE id=?", (company_id,))
        if not comp:
            raise UserError("请选择公司")
        prods = _products(conn, product_ids or [])
        pids = [p["id"] for p in prods]
        lines = ["Dear %s team," % comp["name"], "",
                 "We are a knitwear manufacturer making sweaters for adults, children and babies."
                 if not prods else "We are a knitwear manufacturer and would like to introduce a few of our sweater styles:"]
        lines += _product_lines(prods, checks, prefer_ali=_prefer_ali(comp))
        if comp["match_reason"]:
            lines += ["", "[业务员按匹配依据写一句为什么联系对方：%s]" % comp["match_reason"]]
        else:
            checks.append("缺匹配依据：先补为什么值得联系")
        lines += ["", "If any of these are relevant to your range, we would be glad to share details and discuss your requirements.",
                  "", "Best regards,", "[姓名]", "[公司名称/联系方式 待补]"]
        if comp["status"] != "适合跟进":
            checks.append("线索状态为「%s」：确认适合跟进后再联系" % comp["status"])
        text = apply_signature(conn, "\n".join(lines), kind)
        company_id = comp["id"]
    else:
        inq = inquiry_detail(conn, inquiry_id)
        company_id = inq["company_id"]
        pids = inq["product_ids"]
        prods = _products(conn, pids)
        cur = inq["current"]
        miss = inq["missing"]
        based_on = inq["messages"][-1]["id"] if inq["messages"] else None
        topic = (cur.get("产品方向", {}).get("value", "") + "毛衣").replace("毛衣", " sweaters") if cur.get("产品方向") else "sweaters"
        topic = {"儿童 sweaters": "children's sweaters", "婴儿 sweaters": "baby knitwear", "成人 sweaters": "adult sweaters"}.get(topic, topic)
        lines = ["Dear %s," % "[联系人姓名 待补]", "", "Thank you for your inquiry about %s." % topic]
        noted = []
        if cur.get("数量"):
            noted.append("quantity: %s" % cur["数量"]["value"].replace("约 ", "about ").replace("件", "pcs"))
        mat = cur.get("成分", {}).get("value")
        if mat:
            noted.append("composition requested: %s" % {"纯棉（客户要求）": "100% cotton", "纯羊绒（客户要求）": "100% cashmere",
                                                       "棉": "cotton", "羊毛": "wool", "羊绒": "cashmere", "美利奴羊毛": "merino wool",
                                                       "腈纶": "acrylic", "混纺": "blend"}.get(mat, mat))
        if cur.get("定制要求"):
            noted.append("customization: %s" % {"自有标签": "your own label", "Logo": "logo", "包装/吊牌": "packaging / hang tags",
                                                "刺绣": "embroidery", "提花": "jacquard"}.get(cur["定制要求"]["value"], cur["定制要求"]["value"]))
        if noted:
            lines.append("We have noted your requirements (%s)." % "; ".join(noted))
        if prods:
            lines += ["", "Styles we are considering for you:"] + _product_lines(
                prods, checks, mat, _prefer_ali(one(conn, "SELECT * FROM companies WHERE id=?", (company_id,))))
        elif mat:
            checks.append("客户要求%s，尚未关联已核实产品：不能承诺成分" % mat)
        if miss:
            lines += ["", "To prepare an accurate proposal, could you please confirm:"]
            lines += ["- " + ASK_EN.get(m, m) for m in miss]
        lines += ["", "Once we have the complete specifications, we will check sample arrangements, pricing and a feasible schedule, and come back to you.",
                  "", "Best regards,", "[姓名]", "[公司名称/联系方式 待补]"]
        checks += inq["internal_checks"]
        text = apply_signature(conn, "\n".join(lines), kind)
        inquiry_id = inq["id"]
    if kind in OUTBOUND_KINDS:
        checks.append("发送前核对：收件对象、语言、事实依据、附件与承诺")
    with conn:
        return _insert(conn, "drafts", {
            "inquiry_id": inquiry_id, "company_id": company_id, "product_ids": json.dumps(pids),
            "kind": kind, "version": 1, "body": text, "internal_checks": json.dumps(checks, ensure_ascii=False),
            "status": "待审", "language": "英语", "fact_versions": json.dumps(_fact_versions(conn, pids)),
            "based_on_message_id": based_on, "created_by": who or "规则生成", "created_at": now()})


def _fact_versions(conn, pids):
    """记下草稿引用的每个产品资料当时的版本（更新时间），以后能回查用了哪版事实。"""
    out = {}
    for pid in pids or []:
        p = one(conn, "SELECT updated_at FROM products WHERE id=?", (pid,))
        if p:
            out[str(pid)] = p["updated_at"]
    return out


DRAFT_META = ["recipient_contact_id", "recipient_text", "subject", "language", "attachments"]
# 改这些内容属于实质变更：另存新版本并重新审核
SUBSTANTIAL = {"body": "正文", "recipient_contact_id": "收件人", "recipient_text": "收件人", "attachments": "附件"}


def revise_draft(conn, did, body=None, who="", meta=None):
    """人工修改正文或收件对象/主题/语言/附件：另存新版本（状态回到待审），旧版本原样保留。"""
    old = one(conn, "SELECT * FROM drafts WHERE id=?", (did,))
    if not old:
        raise UserError("草稿不存在")
    if old["kind"] in OUTBOUND_KINDS:
        _ensure_not_stopped(conn, old["inquiry_id"], old["company_id"], "修改外发草稿")
    meta = _pick(meta or {}, DRAFT_META)
    if "recipient_contact_id" in meta:
        meta["recipient_contact_id"] = int(meta["recipient_contact_id"]) if str(meta["recipient_contact_id"] or "").strip() else None
    if "language" in meta and meta["language"] not in LANGUAGES:
        raise UserError("语言只能是：" + "、".join(LANGUAGES))
    new_body = old["body"] if body is None else body
    changes = []
    for k, label in SUBSTANTIAL.items():
        if (k == "body" and new_body != old["body"]) or (k in meta and str(meta[k] or "") != str(old.get(k) or "")):
            if label not in changes:
                changes.append(label)
    root = old["parent_id"] or old["id"]
    ver = conn.execute("SELECT MAX(version) FROM drafts WHERE id=? OR parent_id=?", (root, root)).fetchone()[0]
    d = {k: old[k] for k in ("inquiry_id", "company_id", "product_ids", "kind", "internal_checks", "based_on_message_id",
                             "recipient_contact_id", "recipient_text", "subject", "language", "attachments")}
    d.update(meta)
    pids = json.loads(old["product_ids"] or "[]")
    d.update({"version": ver + 1, "parent_id": root, "body": new_body, "status": "待审", "needs_recheck": 0,
              "fact_versions": json.dumps(_fact_versions(conn, pids)),
              "recheck_reason": ("相对上一版改了：" + "、".join(changes)) if changes else None,
              "created_by": who or "人工修改", "created_at": now()})
    with conn:
        return _insert(conn, "drafts", d)


def draft_ready_problems(conn, d):
    """草稿要改成“可使用”前必须满足的条件；返回问题列表。"""
    probs = []
    if d["needs_recheck"]:
        probs.append("产品资料已改动（%s），请另存新版本后再审" % (d["recheck_reason"] or ""))
    if d["kind"] in OUTBOUND_KINDS:
        if company_stopped(conn, _company_of(conn, d["inquiry_id"], d["company_id"])):
            probs.append("公司已停止联系")
        if not (d.get("recipient_contact_id") or (d.get("recipient_text") or "").strip()):
            probs.append("缺收件对象：先在草稿里填收件人并另存新版本")
        if d.get("recipient_contact_id"):
            pr = one(conn, "SELECT stopped FROM people WHERE id=?", (d["recipient_contact_id"],))
            if not pr:
                probs.append("收件联系人不存在")
            elif pr["stopped"]:
                probs.append("收件联系人已停止联系")
        if "待补" in (d["body"] or ""):
            probs.append("正文里还有“待补”占位，请补完或删掉")
    return probs


def set_draft_status(conn, did, status, who=""):
    status = DRAFT_STATUS_OLD.get(status, status)
    if status not in DRAFT_STATUS:
        raise UserError("草稿状态只能是：" + "、".join(DRAFT_STATUS) + "（工具不发送，没有“已发送”）")
    d = one(conn, "SELECT * FROM drafts WHERE id=?", (did,))
    if not d:
        raise UserError("草稿不存在")
    if status == "可使用":
        probs = draft_ready_problems(conn, d)
        if probs:
            raise UserError("还不能标为可使用：" + "；".join(probs))
    with conn:
        conn.execute("UPDATE drafts SET status=?, reviewed_by=?, reviewed_at=? WHERE id=?", (status, who, now(), did))


def record_contact(conn, data):
    """业务员在现用渠道人工发送后记录。工具本身不发送、不推断送达。"""
    if not (data.get("inquiry_id") or data.get("company_id")):
        raise UserError("请关联采购事项或公司")
    if not (data.get("contacted_at") or "").strip():
        raise UserError("请填写实际联系时间")
    if not (data.get("channel") or "").strip():
        raise UserError("请填写实际渠道（独立站邮件系统/Alibaba 等）")
    did = data.get("draft_id")
    if did:
        d = one(conn, "SELECT * FROM drafts WHERE id=?", (did,))
        if not d:
            raise UserError("草稿 #%s 不存在" % did)
        if d["status"] != "可使用":
            raise UserError("草稿 #%s 状态是「%s」，未审核为“可使用”的草稿不能记为已发送" % (did, d["status"]))
        if (data.get("inquiry_id") and d["inquiry_id"] and int(data["inquiry_id"]) != d["inquiry_id"]) or \
                (data.get("company_id") and d["company_id"] and int(data["company_id"]) != d["company_id"]):
            raise UserError("草稿 #%s 不属于这个事项或公司" % did)
        probs = draft_ready_problems(conn, d)
        if probs:
            raise UserError("草稿 #%s 现在不能用：%s" % (did, "；".join(probs)))
    with conn:
        return _insert(conn, "contact_logs", {
            "inquiry_id": data.get("inquiry_id"), "company_id": data.get("company_id"), "draft_id": did,
            "person_id": data.get("person_id") or None,
            "channel": data["channel"], "contacted_at": data["contacted_at"], "result": data.get("result") or "",
            "result_basis": data.get("result_basis") or "",
            "recorded_by": data.get("recorded_by") or "", "created_at": now()})


# ---------------------------------------------------------------- 待办
def save_task(conn, data, tid=None):
    d = _pick(data, ["inquiry_id", "company_id", "action", "owner", "due_date", "status", "result", "reason"])
    if "status" in d and d["status"] not in TASK_STATUS:
        raise UserError("任务状态只能是：" + "、".join(TASK_STATUS))
    if d.get("status") in ("等待", "失败", "取消") and not (d.get("reason") or "").strip():
        raise UserError("等待、失败或取消请写原因")
    if d.get("status") == "完成":
        d["done_at"] = now()
    d["updated_at"] = now()
    if tid is None:
        if not (d.get("action") or "").strip():
            raise UserError("请写下一行动")
        # 停止联系的公司不再安排新动作（AC-07）
        _ensure_not_stopped(conn, d.get("inquiry_id"), d.get("company_id"), "安排新待办")
        d.setdefault("owner", OWNERS[0])
        d.setdefault("status", "待处理")
        d["created_at"] = d["updated_at"]
        with conn:
            return _insert(conn, "tasks", d)
    old = one(conn, "SELECT * FROM tasks WHERE id=?", (tid,))
    if not old:
        raise UserError("待办不存在")
    merged = {**old, **d}
    reopen = old["status"] in TASK_CLOSED and merged["status"] not in TASK_CLOSED
    moved = any(k in d and d[k] != old[k] for k in ("inquiry_id", "company_id"))
    if (reopen or moved) and merged["status"] not in TASK_CLOSED:
        _ensure_not_stopped(conn, merged["inquiry_id"], merged["company_id"], "重新打开或改挂待办")
    # 注意：任务完成不改变采购事项状态
    with conn:
        _update(conn, "tasks", tid, d)
    return tid


def task_list(conn, owner=None, open_only=True):
    sql = ("SELECT t.*, i.title AS inquiry_title, i.status AS inquiry_status, c.name AS company_name, "
           "COALESCE(i.is_synthetic, c.is_synthetic, 0) AS is_synthetic FROM tasks t "
           "LEFT JOIN inquiries i ON i.id=t.inquiry_id LEFT JOIN companies c ON c.id=COALESCE(t.company_id, i.company_id) WHERE 1=1")
    args = []
    if owner:
        sql += " AND t.owner=?"
        args.append(owner)
    if open_only:
        sql += " AND t.status NOT IN ('完成','取消')"
    sql += " ORDER BY CASE WHEN t.due_date IS NULL OR t.due_date='' THEN 1 ELSE 0 END, t.due_date, t.id"
    return rows(conn.execute(sql, args))


def open_inquiries_without_next_action(conn):
    return rows(conn.execute(
        "SELECT i.id, i.title, i.status, i.owner, i.is_synthetic, c.name AS company_name, c.status AS company_status "
        "FROM inquiries i JOIN companies c ON c.id=i.company_id "
        "WHERE i.status<>'结束' AND c.status<>? AND NOT EXISTS "
        "(SELECT 1 FROM tasks t WHERE t.inquiry_id=i.id AND t.status NOT IN ('完成','取消'))", (STOPPED,)))


# ---------------------------------------------------------------- 单据引用
def add_document(conn, iid, data):
    """登记 PRIVATE 报价/样品文件的引用。新版本另存，旧版本只标记“已有新版本”，内容不改。
    准备单＝还在准备、未经确认；已确认＝有确认人签认的正式单据。工具不定价、不排产。"""
    if not one(conn, "SELECT id FROM inquiries WHERE id=?", (iid,)):
        raise UserError("采购事项不存在")
    if data.get("kind") not in DOC_KINDS:
        raise UserError("单据类型只能是：" + "、".join(DOC_KINDS))
    stage = data.get("stage") or "准备单"
    if stage not in DOC_STAGES:
        raise UserError("单据阶段只能是：" + "、".join(DOC_STAGES))
    if not (data.get("private_ref") or "").strip():
        raise UserError("请填写 PRIVATE 文件位置或名称")
    if not (data.get("version") or "").strip():
        raise UserError("请填写版本")
    if stage == "已确认" and not (data.get("confirmed_by") or "").strip():
        raise UserError("已确认的单据请填写确认人")
    prev = one(conn, "SELECT * FROM documents WHERE inquiry_id=? AND kind=? AND is_current=1 ORDER BY id DESC",
               (iid, data["kind"]))
    with conn:
        if prev:
            conn.execute("UPDATE documents SET is_current=0 WHERE id=?", (prev["id"],))
        return _insert(conn, "documents", {
            "inquiry_id": iid, "kind": data["kind"], "private_ref": data["private_ref"].strip(),
            "version": data["version"].strip(), "doc_date": data.get("doc_date") or "",
            "customer_feedback": data.get("customer_feedback") or "", "stage": stage,
            "confirmed_by": (data.get("confirmed_by") or "").strip() if stage == "已确认" else "",
            "blockers": data.get("blockers") or "", "is_current": 1,
            "supersedes_id": prev["id"] if prev else None, "created_at": now()})


def link_status(ref):
    """单据引用是否还能找到：只检查本机路径是否存在，不打开、不读取文件内容。"""
    r = (ref or "").strip().strip('"')
    if re.match(r"^[A-Za-z]:[\\/]", r) or r.startswith("\\\\") or r.startswith("/"):
        return "可找到" if os.path.exists(r) else "找不到（断链）"
    return "非本机路径，未检查"


def broken_links(conn):
    out = []
    for d in rows(conn.execute("SELECT d.*, i.title AS inquiry_title FROM documents d JOIN inquiries i ON i.id=d.inquiry_id "
                               "WHERE d.is_current=1")):
        st = link_status(d["private_ref"])
        if st.startswith("找不到"):
            out.append({**d, "link": st})
    return out


# ---------------------------------------------------------------- 汇总
def _period(days=7, start=None, end=None, week=False):
    today = datetime.now(TZ).date()
    if week:
        s = today - timedelta(days=today.weekday())
        return s.isoformat(), (s + timedelta(days=7)).isoformat(), "本周（%s 起）" % s.isoformat()
    if start:
        e = end or today.isoformat()
        e_next = (datetime.fromisoformat(e).date() + timedelta(days=1)).isoformat()
        return start, e_next, "%s 至 %s" % (start, e)
    s = (today - timedelta(days=days - 1)).isoformat()
    return s, (today + timedelta(days=1)).isoformat(), "最近 %d 天（%s 起）" % (days, s)


def summary(conn, days=7, owner=None, scope="真实", start=None, end=None, week=False):
    """同源汇总：全部来自实际记录。合成演练与真实业务分开统计，默认只看真实。"""
    if scope not in SCOPES:
        raise UserError("范围只能是：" + "、".join(SCOPES))
    since, until, label = _period(days, start, end, week)
    today = datetime.now(TZ).date().isoformat()
    syn = {"真实": " AND {f}=0", "合成": " AND {f}=1", "全部": ""}[scope]
    q = lambda sql, a=(): rows(conn.execute(sql, a))

    def w(field, own=None):
        cond = syn.format(f=field)
        args = []
        if owner and own:
            cond += " AND %s=?" % own
            args.append(owner)
        return cond, args

    def between(col):
        return " AND %s>=? AND %s<?" % (col, col), [since, until]

    out = {"范围": label + ("，负责人：" + owner if owner else "") + "，数据：" + scope,
           "说明": "全部来自实际记录；草稿、人工联系、需求确认、报价/样品、成交分别统计；合成演练与真实业务分开；不显示送达率或打开率。"}
    c, a = w("co.is_synthetic", "co.owner")
    b, ba = between("co.created_at")
    out["新增公司"] = q("SELECT co.id, co.name, co.status, co.source, co.owner FROM companies co WHERE co.trashed=0" + c + b + " ORDER BY co.id DESC", a + ba)
    alive = q("SELECT co.stage, co.source_type, co.region, co.categories FROM companies co WHERE co.trashed=0" + c, a)
    out["客户按阶段"] = {s: len([x for x in alive if (x["stage"] or "未标记") == s]) for s in CUSTOMER_STAGES}
    dist = {}
    for x in alive:
        k = x["source_type"] or "未填来源"
        dist[k] = dist.get(k, 0) + 1
    out["客户按来源"] = dist
    dist = {}
    for x in alive:
        k = (x["region"] or "未填").strip()
        dist[k] = dist.get(k, 0) + 1
    out["客户按国家/地区"] = dict(sorted(dist.items(), key=lambda kv: -kv[1])[:15])
    b, ba = between("co.updated_at")
    out["已核查线索"] = q("SELECT co.id, co.name, co.status FROM companies co WHERE co.status<>'未核查'" + c + b, a + ba)
    c, a = w("i.is_synthetic", "i.owner")
    b, ba = between("m.created_at")
    out["新增咨询原文"] = q("SELECT m.id, m.inquiry_id, m.channel, m.received_at, co.name AS company_name FROM messages m "
                       "JOIN inquiries i ON i.id=m.inquiry_id JOIN companies co ON co.id=i.company_id "
                       "WHERE m.direction='客户来信'" + c + b, a + ba)
    out["采购事项按状态"] = {s: q("SELECT i.id, i.title, i.owner, co.name AS company_name FROM inquiries i "
                               "JOIN companies co ON co.id=i.company_id WHERE i.status=?" + c, [s] + a)
                         for s in INQUIRY_STATUS}
    dsyn = syn.format(f="COALESCE(i.is_synthetic, co.is_synthetic, 0)")
    b, ba = between("d.created_at")
    out["草稿"] = q("SELECT d.id, d.kind, d.version, d.status, d.inquiry_id, d.company_id FROM drafts d "
                  "LEFT JOIN inquiries i ON i.id=d.inquiry_id LEFT JOIN companies co ON co.id=COALESCE(d.company_id, i.company_id) "
                  "WHERE 1=1" + dsyn + (" AND d.created_by=?" if owner else "") + b, ([owner] if owner else []) + ba)
    b, ba = between("l.created_at")
    out["人工联系记录"] = q("SELECT l.id, l.inquiry_id, l.company_id, l.channel, l.contacted_at, l.result, l.recorded_by FROM contact_logs l "
                       "LEFT JOIN inquiries i ON i.id=l.inquiry_id LEFT JOIN companies co ON co.id=COALESCE(l.company_id, i.company_id) "
                       "WHERE 1=1" + dsyn + (" AND l.recorded_by=?" if owner else "") + b, ([owner] if owner else []) + ba)
    tasks = [t for t in task_list(conn, owner, open_only=False)
             if scope == "全部" or bool(t["is_synthetic"]) == (scope == "合成")]
    out["任务完成"] = [t for t in tasks if t["status"] == "完成" and since <= (t["done_at"] or "") < until]
    out["未结束任务"] = [t for t in tasks if t["status"] not in TASK_CLOSED]
    out["逾期任务"] = [t for t in out["未结束任务"] if t["due_date"] and t["due_date"] < today]
    out["等待或失败"] = [t for t in out["未结束任务"] if t["status"] in ("等待", "失败")]
    out["缺下一行动的未结束事项"] = [i for i in open_inquiries_without_next_action(conn)
                               if (scope == "全部" or bool(i["is_synthetic"]) == (scope == "合成"))
                               and (not owner or i["owner"] == owner)]
    c, a = w("i.is_synthetic", "i.owner")
    docs = q("SELECT d.*, i.title AS inquiry_title FROM documents d JOIN inquiries i ON i.id=d.inquiry_id "
             "WHERE d.is_current=1" + c + " ORDER BY d.kind", a)
    out["当前报价/样品版本"] = docs
    out["引用断链"] = [d for d in docs if link_status(d["private_ref"]).startswith("找不到")]
    out["已记录交易进展"] = out["采购事项按状态"]["交易跟进"]
    st = out["采购事项按状态"]
    out["计数"] = {
        "新增公司": len(out["新增公司"]), "新增咨询原文": len(out["新增咨询原文"]),
        "草稿（生成或修改）": len(out["草稿"]), "其中可使用": len([d for d in out["草稿"] if d["status"] == "可使用"]),
        "人工联系": len(out["人工联系记录"]),
        "需求已核实及以后的事项": sum(len(st[s]) for s in INQUIRY_STATUS[1:5]),
        "已确认报价单": len([d for d in docs if d["kind"] == "报价" and d["stage"] == "已确认"]),
        "已确认样品单": len([d for d in docs if d["kind"] == "样品" and d["stage"] == "已确认"]),
        "交易跟进中": len(st["交易跟进"]), "逾期任务": len(out["逾期任务"]),
        "等待或失败": len(out["等待或失败"]), "缺下一行动": len(out["缺下一行动的未结束事项"]),
    }
    out["异常记录（不分真实/合成）"] = q("SELECT * FROM error_log WHERE created_at>=? AND created_at<? ORDER BY id DESC LIMIT 50", (since, until))
    return out


TABLES = ("products", "product_history", "web_notes", "buyer_profiles", "companies", "people", "inquiries", "messages",
          "drafts", "contact_logs", "tasks", "documents", "error_log",
          "follow_notes", "owner_log", "blacklist", "purchase_categories", "imports", "settings")


def backup(conn):
    """内部完整备份（含 PRIVATE 引用与客户原文），不要对外发送。"""
    out = {"说明": "内部备份，含客户原文与 PRIVATE 单据引用，不对外发送", "导出时间": now(), "版本": VERSION}
    for t in TABLES:
        out[t] = rows(conn.execute("SELECT * FROM %s ORDER BY id" % t))
    return out


# ---------------------------------------------------------------- 自动备份与恢复（G4）
BACKUP_KEEP = 30


def backup_db(conn, data_dir, reason="自动"):
    """用 SQLite 自带的在线备份生成一致的副本（工具运行中也安全），保留最近 BACKUP_KEEP 份。"""
    bdir = os.path.join(data_dir, "backups")
    os.makedirs(bdir, exist_ok=True)
    stamp = datetime.now(TZ).strftime("%Y%m%d_%H%M%S")
    name, n = "marketing_%s.db" % stamp, 1
    while os.path.exists(os.path.join(bdir, name)):  # 同一秒内再备份不覆盖
        n += 1
        name = "marketing_%s_%d.db" % (stamp, n)
    path = os.path.join(bdir, name)
    dst = sqlite3.connect(path)
    try:
        conn.backup(dst)
    finally:
        dst.close()
    chk = sqlite3.connect(path)
    try:
        ok = chk.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        chk.close()
    if not ok:
        log_error(conn, "备份校验失败", path)
        raise UserError("备份文件校验失败：" + path)
    for old in [b for b in list_backups(data_dir) if b["name"].startswith("marketing_")][BACKUP_KEEP:]:
        try:
            os.remove(os.path.join(bdir, old["name"]))
        except OSError:
            pass
    return {"name": name, "path": path, "reason": reason, "at": now()}


def list_backups(data_dir):
    bdir = os.path.join(data_dir, "backups")
    if not os.path.isdir(bdir):
        return []
    out = []
    for n in os.listdir(bdir):
        if (n.startswith("marketing_") or n.startswith("恢复前_")) and n.endswith(".db"):
            fp = os.path.join(bdir, n)
            out.append({"name": n, "size": os.path.getsize(fp), "mtime": os.path.getmtime(fp)})
    out.sort(key=lambda b: (b["mtime"], b["name"]), reverse=True)
    return out


def latest_backup_today(data_dir):
    tag = "marketing_%s_" % datetime.now(TZ).strftime("%Y%m%d")
    return any(b["name"].startswith(tag) for b in list_backups(data_dir))


def restore_db(data_dir, name):
    """用备份替换当前数据库。只在工具关闭时调用；替换前先把当前库另存一份，避免恢复错了无法回退。"""
    bdir = os.path.join(data_dir, "backups")
    src = os.path.join(bdir, os.path.basename(name))
    if not os.path.isfile(src):
        raise UserError("找不到备份：" + name)
    chk = sqlite3.connect(src)
    try:
        if chk.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise UserError("这份备份校验不通过，请换一份")
    finally:
        chk.close()
    cur = os.path.join(data_dir, "marketing.db")
    saved = None
    if os.path.exists(cur):
        saved = os.path.join(bdir, "恢复前_%s.db" % datetime.now(TZ).strftime("%Y%m%d_%H%M%S"))
        shutil.copy2(cur, saved)
    shutil.copy2(src, cur)
    return {"restored": src, "previous_saved_as": saved}


# ---------------------------------------------------------------- 合成演练数据
def seed_demo(conn):
    """整合需求第 7 节的假设演练（500 套婴儿针织套装）。全部标记为合成，不是真实客户或订单。"""
    if one(conn, "SELECT id FROM companies WHERE is_synthetic=1"):
        raise UserError("合成演练数据已存在")
    pid = save_product(conn, {"name": "【合成】婴儿针织套装", "code": "DEMO-B01", "category": "婴儿",
                              "material": "纯棉（历史描述，现行成分待核）", "material_status": "待核实",
                              "moq": "50 sets / 50PCS（件/套含义待核）", "moq_status": "待核实",
                              "moq_custom": "材料定制曾记 50 sets（不能替代普通采购条件）", "moq_custom_status": "待核实",
                              "sizes": "待核", "sizes_status": "待核实",
                              "sample_terms": "历史：7 天 Not Support（不等于不供样）", "sample_status": "待核实",
                              "customization": "标签、包装（各项门槛待核）",
                              "source_ref": "合成：仿三款资料卡写法", "source_version": "合成", "notes": "合成样例，不是真实产品资料",
                              "is_synthetic": 1})
    prof = save_profile(conn, {"name": "【合成】英国婴童自有品牌", "products_focus": "婴儿针织套装（自有标签）",
                               "market": "英国", "buyer_type": "婴童品牌/零售商", "match_rules": "经营婴童针织、做自有标签",
                               "exclude_rules": "只做低价批发、无品牌", "is_synthetic": 1})
    cid = save_company(conn, {"name": "【合成】伦敦咨询客户（公司名待提供）", "region": "待核（收货地伦敦，不推断注册地）",
                              "buyer_type": "待核", "source": "合成演练", "match_reason": "合成：主动询价婴儿套装",
                              "owner": "曹林娜", "status": "适合跟进", "profile_id": prof, "is_synthetic": 1}, force=True)
    iid = create_inquiry(conn, {"company_id": cid, "title": "【合成】婴儿针织套装 500 套", "owner": "曹林娜",
                                "product_ids": [pid], "is_synthetic": 1, "channel": "合成演练",
                                "raw_text": "Hi, we are interested in your baby knit set. We need 500 sets, 100% cotton, "
                                            "with our own label, sizes 6-24 months, delivered to London in November. "
                                            "Please send the price and sample cost/time."})
    generate_draft(conn, "追问", inquiry_id=iid)
    save_task(conn, {"inquiry_id": iid, "action": "补客户收件渠道，审核追问草稿后人工发送并记录", "owner": "曹林娜",
                     "due_date": datetime.now(TZ).date().isoformat()})
    return {"product_id": pid, "company_id": cid, "inquiry_id": iid}



# ================================================================ v1.2 客户档案
def companies_list(conn, trashed=False):
    return rows(conn.execute(
        "SELECT co.*, (SELECT COUNT(*) FROM inquiries i WHERE i.company_id=co.id) AS inquiry_count, "
        "(SELECT COUNT(*) FROM people p WHERE p.company_id=co.id) AS people_count, b.name AS profile_name "
        "FROM companies co LEFT JOIN buyer_profiles b ON b.id=co.profile_id WHERE co.trashed=? "
        "ORDER BY co.pinned DESC, co.id DESC", (1 if trashed else 0,)))


BATCH_FIELDS = ("stage", "intent", "owner", "trashed", "pinned", "groups_text")


def batch_update(conn, ids, data, who=""):
    """批量改阶段/意向/负责人/客群，移入或移出回收站。负责人变更逐条写流转记录。"""
    d = {k: data[k] for k in BATCH_FIELDS if k in data}
    if not ids or not d:
        raise UserError("请选择客户和要改的内容")
    if "owner" in d and d["owner"] not in OWNERS:
        raise UserError("负责人只能是：" + "、".join(OWNERS))
    for cid in ids:
        save_company(conn, {**d, "by": who, "owner_reason": data.get("owner_reason") or "批量转移"}, int(cid), force=True)
    return len(ids)


def add_follow_note(conn, data):
    """跟进小记：状态 + 子标签 + 文字（≤1000 字）。只是内部记录，不代表已联系客户。"""
    cid = data.get("company_id")
    if not cid or not one(conn, "SELECT id FROM companies WHERE id=?", (cid,)):
        raise UserError("请先选择公司")
    status = data.get("status") or ""
    if status and status not in FOLLOW_STATUS:
        raise UserError("跟进状态只能是：" + "、".join(FOLLOW_STATUS))
    tags = _tags_json(data.get("tags") or [])
    text = (data.get("text") or "").strip()
    if not (status or text or json.loads(tags)):
        raise UserError("小记至少要选状态、子标签或写内容")
    if len(text) > 1000:
        raise UserError("小记最多 1000 字")
    t = now()
    with conn:
        nid = _insert(conn, "follow_notes", {"company_id": cid, "inquiry_id": data.get("inquiry_id") or None,
                                             "status": status, "tags": tags, "text": text,
                                             "created_by": data.get("by") or "", "created_at": t})
        upd = {"last_note_at": t, "updated_at": t, "follow_tags": tags}
        if status:
            upd["follow_status"] = status
        _update(conn, "companies", cid, upd)
    return nid


def company_detail(conn, cid):
    c = one(conn, "SELECT * FROM companies WHERE id=?", (cid,))
    if not c:
        raise UserError("公司不存在")
    return {"company": c, "people": people_of(conn, cid),
            "notes": rows(conn.execute("SELECT * FROM follow_notes WHERE company_id=? ORDER BY id DESC", (cid,))),
            "owner_log": rows(conn.execute("SELECT * FROM owner_log WHERE company_id=? ORDER BY id DESC", (cid,))),
            "inquiries": rows(conn.execute("SELECT id, title, status, owner, source_type, flag, is_spam, updated_at "
                                           "FROM inquiries WHERE company_id=? ORDER BY id DESC", (cid,))),
            "contacts": rows(conn.execute("SELECT * FROM contact_logs WHERE company_id=? OR inquiry_id IN "
                                          "(SELECT id FROM inquiries WHERE company_id=?) ORDER BY id DESC", (cid, cid))),
            "blacklist_hits": blacklist_hits(conn, emails=[p["channel"] for p in people_of(conn, cid)] + [c["contact_channel"]],
                                             website=c["website"], country=c["region"])}


# 采购品类（自定义标签，产品人群“成人/儿童/婴儿”另算）
def categories(conn):
    return [r["name"] for r in rows(conn.execute("SELECT name FROM purchase_categories ORDER BY id"))]


def add_category(conn, name):
    name = (name or "").strip()
    if not name:
        raise UserError("品类名称不能为空")
    with conn:
        conn.execute("INSERT OR IGNORE INTO purchase_categories (name, created_at) VALUES (?,?)", (name, now()))
    return categories(conn)


# 黑名单：只提示，不自动删除或拒收
def add_black(conn, data):
    kind, value = data.get("kind"), (data.get("value") or "").strip().lower()
    if kind not in BLACK_KINDS:
        raise UserError("黑名单类型只能是：" + "、".join(BLACK_KINDS))
    if not value:
        raise UserError("请填写要屏蔽的内容")
    if kind == "域名":
        value = norm_website(value.lstrip("@"))
    with conn:
        return _insert(conn, "blacklist", {"kind": kind, "value": value, "reason": data.get("reason") or "",
                                           "created_by": data.get("by") or "", "created_at": now()})


def remove_black(conn, bid):
    with conn:
        conn.execute("DELETE FROM blacklist WHERE id=?", (bid,))


def blacklist_hits(conn, emails=(), website=None, country=None):
    hits = []
    bl = rows(conn.execute("SELECT * FROM blacklist"))
    if not bl:
        return hits
    ems = [(e or "").strip().lower() for e in emails if e and "@" in e]
    doms = {e.split("@", 1)[1] for e in ems}
    if website:
        doms.add(norm_website(website))
    ctry = (country or "").strip().lower()
    for b in bl:
        v = b["value"]
        if (b["kind"] == "邮箱" and v in ems) or (b["kind"] == "域名" and v in doms) or \
                (b["kind"] == "国家/地区" and ctry and (v == ctry or v in ctry)):
            hits.append("%s「%s」在黑名单%s" % (b["kind"], v, "（%s）" % b["reason"] if b["reason"] else ""))
    return hits


def get_setting(conn, key, default=""):
    r = one(conn, "SELECT value FROM settings WHERE key=?", (key,))
    return r["value"] if r else default


def set_setting(conn, key, value):
    with conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?,?)", (key, str(value)))


# ================================================================ v1.2 粘贴导入
def create_import(conn, data, *, version_registry=None):
    """保存粘贴的原文（只追加，不改），状态“待核”。"""
    import llm
    kind = data.get("kind")
    if kind not in IMPORT_KINDS:
        raise UserError("导入类型只能是：" + "、".join(IMPORT_KINDS))
    src = data.get("source") or "其他"
    if src not in IMPORT_SOURCES:
        raise UserError("来源只能是：" + "、".join(IMPORT_SOURCES))
    text = llm.html_to_text(data.get("raw_text") or "")
    if len(text) < 10:
        raise UserError("粘贴的内容太短，请把整页内容复制过来")
    st = data.get("source_type") or ""
    if st and st not in SOURCE_TYPES:
        raise UserError("客户来源只能是：" + "、".join(SOURCE_TYPES))
    if version_registry is None and data.get("by") == "登记产品采集":
        raise UserError("此采集身份仅用于已登记的产品任务")
    with candidate_versions.candidate_transaction(conn) if version_registry is not None else conn:
        iid = _insert(conn, "imports", {
            "kind": kind, "source": src, "source_type": st, "page_url": data.get("page_url") or "",
            "raw_text": text, "payload_json": json.dumps(data["payload"], ensure_ascii=False) if data.get("payload") else None,
            "result_json": json.dumps(data["result"], ensure_ascii=False) if data.get("result") else None,
            "parsed_by": data.get("parsed_by") or None, "status": "待核",
            "created_by": data.get("by") or "", "created_at": now()})
        if version_registry is not None:
            candidate_versions.register_version(conn, iid, version_registry)
        return iid


def _is_collected(conn, imp_id, created_by):
    if created_by == "登记产品采集":
        return True
    present = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='d09_collection_receipts'").fetchone()
    return bool(present and conn.execute(
        "SELECT 1 FROM d09_collection_receipts WHERE import_id=?", (imp_id,)).fetchone())


def _parse_scope(conn, d09_task_id):
    table = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='d09_collection_receipts'").fetchone()
    if not table:
        if d09_task_id is not None:
            raise UserError("采集任务缺少对应回执")
        return " AND COALESCE(created_by,'')<>?", ("登记产品采集",)
    ownership = "SELECT 1 FROM d09_collection_receipts r WHERE r.import_id=imports.id"
    if d09_task_id is None:
        return " AND COALESCE(created_by,'')<>? AND NOT EXISTS (" + ownership + ")", ("登记产品采集",)
    return (" AND EXISTS (" + ownership + " AND r.task_id=? AND json_extract(r.receipt_json,'$.status')='parsing')",
            (d09_task_id,))


def parse_prepare(conn, imp_id, *, d09_task_id=None):
    """读出待解析的导入记录和模型设置（短暂占用数据库）。"""
    import llm
    scope, args = _parse_scope(conn, d09_task_id)
    imp = one(conn, "SELECT * FROM imports WHERE id=?" + scope, (imp_id, *args))
    if not imp:
        raise UserError("导入记录不存在或须由原采集任务继续解析")
    if imp["status"] != "待核":
        raise UserError("这条已%s，不能重新解析" % imp["status"])
    if d09_task_id is not None:
        return imp, None, False
    selected=get_setting(conn,'llm_model',llm.DEFAULT_MODEL)
    if get_setting(conn,'llm_source','local')=='network':
        selected={'source':'network','network':json.loads(get_setting(conn,'llm_network','{}'))}
    return imp,selected,get_setting(conn,'llm_enabled','1')=='1'


def parse_run(imp, model, enabled, use_llm=True):
    """按资料类型选择获准的解析路径。返回 (结果, 解析方, 说明, 错误)。"""
    import llm
    rule_scope = "提取网址与标注的产品规格，待核" if imp["kind"] == "产品" else "只取邮箱/网址"
    if use_llm and enabled:
        if isinstance(model, dict) and (
                imp.get("source") not in ("独立站", "阿里国际站") or imp.get("source_type")
                or imp.get("payload_json") or imp.get("created_by") == "登记产品采集"
                or not llm.public_product_text(imp["kind"], imp["raw_text"])):
            return llm.rule_parse(imp["kind"], imp["raw_text"]), "本地规则", \
                "含保密或未分类资料，仅使用本地规则（%s），未外发" % rule_scope, None
        try:
            res, by = llm.parse(imp["kind"], imp["raw_text"], model)
            note = "AI 建议（%s%s）·待核" % ("" if isinstance(model,dict) else "本机 ",by)
            if len(imp["raw_text"]) > llm.MAX_CHARS:
                note += "；原文超过 %d 字，只解析了前面部分" % llm.MAX_CHARS
            return res, by, note, None
        except llm.LLMError as e:
            return llm.rule_parse(imp["kind"], imp["raw_text"]), "本地规则", \
                "%s不可用，已改用本地规则（%s）：%s" % ("网络模型" if isinstance(model, dict) else "本机模型", rule_scope, e), str(e)
    return llm.rule_parse(imp["kind"], imp["raw_text"]), "本地规则", "未启用模型，" + rule_scope, None


def parse_save(conn, imp_id, res, by, note, err=None, *, d09_task_id=None):
    import llm
    if by == "本地规则":
        snapshot = candidate_versions.version_for_import(conn, imp_id)
        if snapshot and d09_task_id is None:
            # Versioned extracts may contain table fragments or several fields on one line.
            # Keep the editable candidate consistent with the evidence used for comparisons.
            res = dict(res, code=snapshot["style"])
            original_fields = (res.get("material"), res.get("sizes"), res.get("moq"), res.get("moq_custom"))
            evidence = []
            for key, field in (("material", "composition"), ("sizes", "sizes"), ("moq", "moq"),
                               ("moq_custom", "moq_custom"), ("construction", "construction"), ("gauge", "gauge")):
                fact = snapshot["fields"].get(field)
                if not fact and key in ("construction", "gauge"):
                    continue
                evidence_map = res.get("field_evidence", {})
                parsed = evidence_map.get(key, {})
                if parsed.get("state") == "conflict":
                    continue
                if fact and (parsed.get("value") != fact["value"] or not parsed.get("line_start")):
                    # Registered extracts may be pipe-delimited. Validate the individual cell before using it as a candidate.
                    label = llm._PRODUCT_LABELS[key][0]
                    verified = llm._product_specs(f'{label}: {fact["value"]}')["field_evidence"][key]
                    fact = dict(fact, value=verified["value"])
                    evidence_map[key] = dict(fact, source=snapshot["source_ref"], revision=snapshot["revision"],
                                             state=verified["state"], reason=verified["reason"])
                elif not fact and parsed.get("value"):
                    evidence_map[key] = dict(value="", raw="", label=field, locator=snapshot["source_ref"],
                                             state="missing", reason="本版未摘录该字段，留空待核。")
                res[key] = fact["value"] if fact else ""
                if fact:
                    evidence.append(f'{snapshot["revision"]} · {fact["locator"]} · {fact["raw"]}')
            if original_fields != (res["material"], res["sizes"], res["moq"], res["moq_custom"]) or not res.get("notes"):
                res["notes"] = "\n".join(evidence)
        product = conn.execute("SELECT raw_text FROM imports WHERE id=? AND kind='产品'", (imp_id,)).fetchone()
        if product:
            res = dict(res, differences=product_source_differences(product["raw_text"], res))
    scope, args = _parse_scope(conn, d09_task_id)
    with conn:
        saved = conn.execute("UPDATE imports SET result_json=?, parsed_by=?, parse_note=? WHERE id=? AND status='待核'" + scope,
                             (json.dumps(res, ensure_ascii=False), by, note, imp_id, *args))
        if saved.rowcount != 1:
            raise UserError("候选或任务状态已改变，解析结果未写入")
    if err:
        log_error(conn, "本机模型不可用", err, "导入#%s" % imp_id)
    return import_detail(conn, imp_id)


def parse_import(conn, imp_id, use_llm=True):
    """按资料与设置解析，结果仍须人工核对。"""
    imp, model, enabled = parse_prepare(conn, imp_id)
    return parse_save(conn, imp_id, *parse_run(imp, model, enabled, use_llm))


def import_detail(conn, imp_id):
    imp = one(conn, "SELECT * FROM imports WHERE id=?", (imp_id,))
    if not imp:
        raise UserError("导入记录不存在")
    res = json.loads(imp["result_json"] or "{}")
    imp["result"] = res
    hints = {"duplicates": [], "blacklist": [], "product_same_code": None}
    if imp["kind"] in ("客户", "询盘"):
        emails = [x.get("email") for x in res.get("contacts", [])] + [res.get("email")]
        key = {"name": res.get("company") or "", "website": res.get("website") or "",
               "contact_channel": next((e for e in emails if e), "")}
        if any(key.values()):
            hints["duplicates"] = find_duplicates(conn, key)
        hints["blacklist"] = blacklist_hits(conn, emails=emails, website=res.get("website"), country=res.get("country"))
    if imp["kind"] == "产品" and (res.get("code") or "").strip():
        hints["product_same_code"] = one(conn, "SELECT id, name, code FROM products WHERE code=?", (res["code"].strip(),))
    if imp["kind"] == "产品":
        version = candidate_versions.version_for_import(conn, imp_id)
        if version:
            imp["candidate_version"] = version
            imp["related_versions"] = candidate_versions.list_product_versions(conn, version["id"])
    if _is_collected(conn, imp_id, imp["created_by"]):
        from sweater_batch import managed_candidate
        imp["d09_receipt_status"] = managed_candidate(conn, imp) or "needs_reconciliation"
    imp["hints"] = hints
    return imp


def imports_list(conn, status="待核"):
    q = "SELECT id, kind, source, source_type, page_url, parsed_by, parse_note, status, target_type, target_id, " \
        "created_by, created_at, confirmed_by, confirmed_at, substr(raw_text,1,120) AS preview FROM imports"
    if status:
        return rows(conn.execute(q + " WHERE status=? ORDER BY id DESC", (status,)))
    return rows(conn.execute(q + " ORDER BY id DESC LIMIT 200"))


def discard_import(conn, imp_id, who="", reason=""):
    imp = one(conn, "SELECT status,created_by FROM imports WHERE id=?", (imp_id,))
    if imp and _is_collected(conn, imp_id, imp["created_by"]):
        from sweater_batch import OPERATORS
        if who not in OPERATORS:
            raise UserError("请选择核对这条采集候选的业务员")
    if not imp or imp["status"] != "待核":
        raise UserError("只有“待核”的导入可以放弃")
    with conn:
        changed = conn.execute("""UPDATE imports SET status='放弃',confirmed_by=?,confirmed_at=?,parse_note=?
            WHERE id=? AND status='待核'""", (who, now(), reason or "人工放弃", imp_id))
        if changed.rowcount != 1:
            raise UserError("候选已由其他操作处理")


def _src_label(imp):
    if imp["created_by"] == "登记产品采集":
        return "登记页面留档#%s" % imp["id"]
    return "%s粘贴导入#%s" % (imp["source"], imp["id"])


PRODUCT_IMPORT_FIELDS = ["name", "code", "category", "material", "moq", "moq_custom", "sizes", "sample_terms",
                         "lead_time", "customization", "description", "notes"]


def confirm_import(conn, imp_id, data, who="", force=False):
    owner = conn.execute("SELECT created_by FROM imports WHERE id=?", (imp_id,)).fetchone()
    if owner and _is_collected(conn, imp_id, owner[0]):
        from d09_collect import _write, _CollectTransaction
        from sweater_batch import OPERATORS, managed_candidate
        with _write(conn):
            imp = one(conn, "SELECT * FROM imports WHERE id=?", (imp_id,))
            if who not in OPERATORS or managed_candidate(conn, imp) != "success":
                raise UserError("请由业务员核对采集成功且来源已绑定的候选后确认")
            original = json.loads(imp["result_json"])
            if data.get("code") != original["code"] or (data.get("url") and data["url"] != imp["page_url"]):
                raise UserError("登记款号或来源地址与候选不符")
            return _confirm_import(_CollectTransaction(conn), imp_id, data, who, force)
    return _confirm_import(conn, imp_id, data, who, force)


def _confirm_import(conn, imp_id, data, who, force):
    """业务员核对、修改后确认入库。导入的产品事实一律“来源候选”；同款号已存在只记冲突，不覆盖。"""
    imp = one(conn, "SELECT * FROM imports WHERE id=?", (imp_id,))
    if not imp:
        raise UserError("导入记录不存在")
    if imp["status"] != "待核":
        raise UserError("这条已%s" % imp["status"])
    kind, today = imp["kind"], datetime.now(TZ).date().isoformat()
    src = _src_label(imp)
    is_ali = imp["source"] == "阿里国际站"
    result = {}
    if kind == "产品":
        version = candidate_versions.version_for_import(conn, imp_id)
        if version and version["channel"] == "simulation":
            raise UserError("模拟版本仅供核对，不可确认入库")
        d = {k: (data.get(k) or "").strip() for k in PRODUCT_IMPORT_FIELDS if k in data}
        if not d.get("name"):
            raise UserError("产品名称必填")
        if d.get("category") and d["category"] not in CATEGORIES:
            d["category"] = ""
        url = (data.get("url") or imp["page_url"] or "").strip()
        same = one(conn, "SELECT * FROM products WHERE code=?", (d["code"],)) if d.get("code") else None
        if same:
            diffs = ["%s：现有「%s」，%s写「%s」" % (k, same[k] or "", src, v) for k, v in d.items()
                     if k not in ("notes", "description") and v and str(same.get(k) or "") != v]
            upd = {"ali_url" if is_ali else "site_url": url} if url and not same["ali_url" if is_ali else "site_url"] else {}
            if d.get("description") and not (same["description"] or "").strip():
                upd["description"] = d["description"]
            if diffs:
                upd["conflicts"] = ((same["conflicts"] or "") + "\n" + today + " " + "；".join(diffs)).strip()
            if upd:
                save_product(conn, upd, same["id"], who)
            pid, result = same["id"], {"product_id": same["id"], "conflicts": diffs, "existing": True}
        else:
            d.update({s: "来源候选" for _, s in FACT_PAIRS})
            d.update({"source_ref": url or src, "source_version": version["revision"] if version else today, "notes": ((d.get("notes") or "") + "\n" + src).strip()})
            if url:
                d["ali_url" if is_ali else "site_url"] = url
            pid = save_product(conn, d, who=who)
            result = {"product_id": pid, "existing": False}
        target = ("产品", pid)
    else:
        cid = data.get("company_id")
        if cid:
            if not one(conn, "SELECT id FROM companies WHERE id=?", (cid,)):
                raise UserError("所选公司不存在")
            cid = int(cid)
        else:
            name = (data.get("company") or "").strip()
            if not name:
                raise UserError("公司名称必填；原文没写就填“待补：”加联系人或邮箱")
            st = data.get("source_type") or imp["source_type"] or ("阿里询盘" if is_ali else "独立站表单" if imp["source"] == "独立站" else "邮件" if imp["source"] == "邮件" else "其他")
            cats = data.get("categories")
            if isinstance(cats, list):
                cats = "、".join(cats)
            cdata = {"name": name, "website": data.get("website") or "", "region": data.get("country") or "",
                     "buyer_type": data.get("business_type") or "", "source": src, "source_type": st,
                     "checked_at": today, "owner": data.get("owner") or who or OWNERS[0], "status": "未核查",
                     "stage": data.get("stage") if data.get("stage") in CUSTOMER_STAGES else "未标记",
                     "categories": cats or "", "notes": data.get("notes") or "",
                     "contact_channel": data.get("email") or ""}
            cid = save_company(conn, cdata, force=force)
            people = data.get("contacts") or []
            if kind == "询盘" and (data.get("contact_name") or data.get("email")):
                people = [{"name": data.get("contact_name") or "", "email": data.get("email") or ""}]
            for p in people:
                ch = (p.get("email") or p.get("phone") or "").strip()
                if (p.get("name") or "").strip() or ch:
                    save_person(conn, {"company_id": cid, "name": p.get("name") or "", "title": p.get("title") or "",
                                       "channel": ch, "source": src, "checked_at": today})
        result = {"company_id": cid}
        target = ("公司", cid)
        msg = (data.get("buyer_message") or "").strip()
        if kind == "询盘" or msg:
            st = data.get("source_type") or imp["source_type"] or ("阿里询盘" if is_ali else "独立站表单" if imp["source"] == "独立站" else "邮件")
            iid = create_inquiry(conn, {"company_id": cid, "title": data.get("title") or (data.get("product") or "导入询盘")[:40],
                                        "owner": data.get("owner") or who or OWNERS[0], "channel": st,
                                        "received_at": data.get("received_at") or today,
                                        "raw_text": msg or imp["raw_text"]})
            with conn:
                _update(conn, "inquiries", iid, {"source_type": st, "is_spam": 1 if data.get("is_spam") in (True, 1, "1", "true") else 0,
                                                 "import_id": imp_id})
            result["inquiry_id"] = iid
            if kind == "询盘":
                target = ("采购事项", iid)
    with conn:
        _update(conn, "imports", imp_id, {"status": "已入库", "target_type": target[0], "target_id": target[1],
                                          "confirmed_by": who, "confirmed_at": now()})
    return result


# 独立站导入口（预留）：网站表单字段按这里约定，进来先是“待核”，人工确认后入库
INTAKE_FIELDS = {"name": "联系人", "email": "邮箱", "company": "公司", "country": "国家/地区", "website": "官网",
                 "product": "感兴趣产品", "quantity": "数量", "message": "留言", "page_url": "提交页面", "submitted_at": "提交时间"}


def intake(conn, payload):
    if not isinstance(payload, dict) or not (payload.get("message") or "").strip():
        raise UserError("留言（message）不能为空")
    unknown = [k for k in payload if k not in INTAKE_FIELDS]
    lines = ["%s：%s" % (INTAKE_FIELDS[k], str(payload[k]).strip()) for k in INTAKE_FIELDS if str(payload.get(k) or "").strip()]
    res = {"company": payload.get("company") or "", "country": payload.get("country") or "",
           "contact_name": payload.get("name") or "", "email": payload.get("email") or "", "website": payload.get("website") or "",
           "product": payload.get("product") or "", "quantity": payload.get("quantity") or "", "material": "", "deadline": "",
           "destination": "", "is_spam": False, "spam_reason": "", "missing": [], "summary_zh": "",
           "buyer_message": (payload.get("message") or "").strip()}
    iid = create_import(conn, {"kind": "询盘", "source": "独立站", "source_type": "独立站表单",
                               "page_url": payload.get("page_url") or "", "raw_text": "\n".join(lines),
                               "payload": payload, "result": res, "parsed_by": "表单字段"})
    if unknown:
        with conn:
            _update(conn, "imports", iid, {"parse_note": "表单有未约定字段（已保存在原始数据里）：%s" % "、".join(unknown)})
    return iid

# Provision only at the trusted employee gateway. No defaults for identities or keys.
WORKBENCH=None

def workbench_config():
    return WORKBENCH() if callable(WORKBENCH) else WORKBENCH


def send_workbench(conn,iid,employee,config,transport=None,*,read_lock=None):
    from contextlib import nullcontext
    import hashlib,hmac,time,http.client
    if not employee or not config or employee not in config['employees']:
        raise UserError('未授权发送')
    actor,staff_key=config['employees'][employee]
    owner=config.get('owners',{}).get(actor)
    mode=config.get('scope_mode','strict_pairs')
    shared=mode=='all_eligible'
    if mode not in ('all_eligible','strict_pairs') or shared!=(config.get('grants',{}).get(actor)=='all_eligible'):
        raise UserError('交接授权模式不一致')
    if not shared and not owner:raise UserError('未绑定负责人')
    service=config['service_key']
    if not actor or not all(isinstance(k,bytes) and len(k)>=32 for k in (staff_key,service)) or staff_key==service:
        raise UserError('身份未配置')
    with read_lock if read_lock is not None else nullcontext():
        row=one(conn,"""SELECT i.id,i.title,i.company_id,c.name,i.updated_at,c.updated_at AS company_time
        FROM inquiries i JOIN companies c ON c.id=i.company_id
        WHERE i.id=? AND (?=1 OR (i.owner=? AND c.owner=?)) AND i.is_spam=0 AND i.is_synthetic=0
        AND c.is_synthetic=0 AND c.trashed=0 AND c.status IN (?,?) AND i.summary_checked=1
        AND i.status IN (?,?,?,?,?) AND coalesce(i.flag,'')=''""",
        (iid,int(shared),owner,owner,*COMPANY_STATUS[:2],*INQUIRY_STATUS[:-1]))
    if not row or (not shared and (row['company_id'],iid) not in config.get('grants',{}).get(actor,())):
        raise UserError('请核实归属、授权、状态与需求摘要')
    instance=config['instance']
    version=max(int(datetime.fromisoformat(row[k]).timestamp()*1000000) for k in ('updated_at','company_time'))
    item=dict(id=str(iid),version=version,invalid=False,fields=dict(customer_name=row['name'],product=row['title'],
              customer_channel='marketing',reference=str(row['company_id'])))
    trace=hashlib.sha256(f'{instance}:{iid}:{version}'.encode()).hexdigest()
    payload=dict(instance=instance,actor=actor,item=item,at=int(time.time()),trace=trace)
    if shared:payload['scope_mode']=mode
    body=json.dumps(payload,
                    sort_keys=True,separators=(',',':')).encode()
    if len(body)>65536:raise UserError('交接包过大')
    host=config['host']
    if shared and host!='127.0.0.1':raise UserError('交接地址无效')
    if not re.fullmatch('[A-Za-z0-9.-]+',host):raise UserError('交接地址无效')
    origin='https://'+host+':8784'
    desk_url=config.get('desk_url') if shared else origin+'/desk'
    if not desk_url or not re.fullmatch(r'https://[A-Za-z0-9.-]+:8784/desk',desk_url):
        raise UserError('工作台跳转地址未配置')
    headers={'Origin':origin,'Content-Type':'application/json','Idempotency-Key':trace,
             'X-Service':hmac.digest(service,body,'sha256').hex(),'X-Employee':hmac.digest(staff_key,body,'sha256').hex()}
    if transport:
        receipt=transport(body,headers)
    else:
        client=http.client.HTTPSConnection(host,8784,timeout=8)
        try:
            client.request('POST','/api/inquiry-drafts/marketing',body,headers)
            response=client.getresponse()
            if response.status!=200:raise UserError('交接未确认')
            receipt=json.loads(response.read(4096))
        finally:client.close()
    if receipt.get('trace')!=trace or receipt.get('version')!=version or not re.fullmatch('[a-f0-9]{32}',receipt.get('id','')):
        raise UserError('回执不符')
    return dict(url=desk_url+'/inquiries?draft='+receipt['id'],state=receipt['state'],trace=trace)
