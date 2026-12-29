"""Dot 画像、人工审核和按需调度。默认仅模拟，不启动后台发送。"""
import csv
import io
import json
import os
import re
import smtplib
import ssl
import stat
from contextlib import nullcontext
from datetime import datetime, time, timedelta, timezone
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import core
from core import UserError, _insert, _update, one, rows

OUTREACH_LANGUAGES = ("EN", "DE", "FR", "ES", "JA", "ZH")
PRODUCT_LINE_CATEGORY_MAP = {
    "M-PO": "成人", "W-PO": "成人", "W-CA": "成人", "K-PO": "儿童",
    "K-CA": "儿童", "B-SET": "婴儿", "B-ROM": "婴儿", "B-BLK": "婴儿",
}
_FIELDS = {
    "dot_lead_id": ("线索ID", "lead_id"), "name": ("公司名称", "company_name"),
    "website": ("官网",), "region": ("地区", "国家", "国家/地区", "地区/国家"),
    "buyer_type": ("采购商类型",), "contact_channel": ("邮箱", "email"),
    "email_grade": ("邮箱等级",), "product_lines": ("产品线",),
    "comm_language": ("沟通语言", "language"), "timezone_hint": ("时区", "timezone"),
    "source": ("来源",), "checked_at": ("核查日期",), "match_reason": ("匹配依据",),
    "evidence_summary": ("证据摘要",), "contact_name": ("联系人",), "title": ("岗位",),
}
_DOMAIN = r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}"


def _valid_email(address):
    local, _, domain = address.partition("@")
    return (len(address) <= 254 and len(local) <= 64 and
            re.fullmatch(r"[\w%+'-]+(?:\.[\w%+'-]+)*", local, re.ASCII) and
            re.fullmatch(_DOMAIN, domain, re.I | re.ASCII))


def _domain(address):
    parts = address.lower().split("@")[-1].split(".")
    # shortcut: 覆盖常用二级后缀，扩展市场时核对当地公共后缀。
    suffix = len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in {"co", "com", "org", "net", "ac"}
    return ".".join(parts[-3 if suffix else -2:])


def resolve_safe_import_path(file_path, allowed_root=None):
    root = Path(allowed_root or os.environ.get("ZQ_DOT_IMPORT_ROOT") or Path(__file__).parent / "dot_import")
    path = Path(file_path)
    if ".." in str(path) or path.drive.startswith("\\\\") or root.drive.startswith("\\\\"):
        raise UserError("不允许跨目录或网络路径")
    if not path.is_absolute():
        path = root / path
    try:
        for part in (path, *path.parents, root, *root.parents):
            if part.is_symlink() or (hasattr(part, "is_junction") and part.is_junction()):
                raise UserError("导入路径不可含链接")
        root = root.resolve(strict=True)
        resolved = path.resolve(strict=True)
        info = resolved.stat()
        if (not root.is_dir() or not resolved.is_relative_to(root) or not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1 or (os.name == "nt" and ":" in str(resolved)[2:])):
            raise UserError("仅允许导入指定目录内的独立普通文件")
        return resolved
    except (OSError, ValueError) as exc:
        raise UserError("导入文件或目录不可用") from exc


def parse_dot_csv(text):
    if not isinstance(text, str):
        raise UserError("请传入 CSV 文本")
    try:
        reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), strict=True)
        if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise UserError("CSV 缺少表头或列名重复")
        return list(reader)
    except csv.Error as exc:
        raise UserError("CSV 格式错误") from exc


def _name_key(name):
    return "".join(name.casefold().split())


def _profile(record):
    if not isinstance(record, dict) or None in record:
        raise UserError("列数或记录格式有误")
    fields = {}
    for key, value in record.items():
        if isinstance(value, list) and key in ("产品线", "product_lines") and all(isinstance(x, str) for x in value):
            value = ",".join(value)
        if not isinstance(key, str) or not isinstance(value, (str, int, float, type(None))):
            raise UserError("字段格式有误")
        fields[key.strip().lower()] = str(value or "").strip()
    data = {field: next((fields[k.lower()] for k in (*aliases, field) if fields.get(k.lower())), "")
            for field, aliases in _FIELDS.items()}
    data["contact_channel"] = data["contact_channel"].lower()
    if not data["name"] or not _valid_email(data["contact_channel"]):
        raise UserError("缺少公司名称或邮箱格式不合法")
    return data


def import_dot_leads(conn, records=None, file_path=None, allowed_root=None, batch_code="", who="Dot桥接"):
    if file_path is not None:
        if records is not None:
            raise UserError("只能选择一种导入方式")
        path = resolve_safe_import_path(file_path, allowed_root)
        if path.suffix.lower() not in (".csv", ".json"):
            raise UserError("仅支持 CSV 或 JSON")
        try:
            with path.open(encoding="utf-8-sig", newline="") as f:
                info = os.fstat(f.fileno())
                if info.st_nlink != 1 or not os.path.samestat(info, resolve_safe_import_path(path, allowed_root).stat()):
                    raise UserError("导入文件已变化")
                records = json.load(f) if path.suffix.lower() == ".json" else parse_dot_csv(f.read())
        except (OSError, ValueError) as exc:
            raise UserError("请检查 UTF-8 编码和文件格式") from exc
    if not isinstance(records, list) or not isinstance(batch_code, str):
        raise UserError("请传入 Dot 记录列表及文本批次号")
    stats = dict(total=len(records), inserted=0, enriched=0, skipped_duplicate=0,
                 skipped_batch_domain_duplicate=0, skipped_stopped=0, errors=[], company_ids=[])
    batch = "dot_batch:" + batch_code.strip()
    now = core.now()
    with conn:
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        seen = set(json.loads(core.get_setting(conn, batch, "[]"))) if batch_code.strip() else set()
        companies = {c["id"]: c for c in rows(conn.execute("SELECT * FROM companies"))}
        people = {}
        index = {}

        def index_company(c):
            for field, value in (("name", _name_key(c["name"])), ("site", core.norm_website(c["website"])),
                                 ("email", core.norm_contact(c["contact_channel"]))):
                if value:
                    index.setdefault((field, value), set()).add(c["id"])

        for c in companies.values():
            index_company(c)
        for p in conn.execute("SELECT company_id,channel,stopped FROM people"):
            address = core.norm_contact(p["channel"])
            people.setdefault(address, []).append(p)
            index.setdefault(("email", address), set()).add(p["company_id"])
        for n, record in enumerate(records, 1):
            try:
                d = _profile(record)
            except UserError as exc:
                stats["errors"].append(f"第 {n} 条：{exc}")
                continue
            name, email = _name_key(d["name"]), d["contact_channel"]
            site = core.norm_website(d["website"])
            contacts = people.get(email, [])
            ids = set().union(*(index.get(key, ()) for key in (("name", name), ("site", site), ("email", email))))
            matches = [companies[cid] for cid in ids]
            keys = {"name:" + name, "domain:" + _domain(email)}
            keys.update("id:" + str(c["id"]) for c in matches)
            if keys & seen:
                stats["skipped_batch_domain_duplicate"] += 1
                continue
            if any(c["status"] == core.STOPPED or c["trashed"] for c in matches) or any(p["stopped"] for p in contacts):
                stats["skipped_stopped"] += 1
                continue
            if len(matches) > 1:
                stats["errors"].append(f"第 {n} 条匹配多家公司，请人工核对")
                continue
            contact_name, title = d.pop("contact_name"), d.pop("title")
            source = d["source"] or "Dot"
            if matches:
                c = matches[0]
                changes = {k: v for k, v in d.items() if v and not (c[k] or "").strip()}
                if "website" in changes:
                    changes["website_norm"] = site
                if "contact_channel" in changes:
                    changes["contact_norm"] = email
                if changes:
                    _update(conn, "companies", c["id"], dict(changes, updated_at=now))
                    c.update(changes)
                stats["enriched" if changes or not contacts else "skipped_duplicate"] += 1
            else:
                c = dict(d, source=source, website_norm=site, contact_norm=email,
                         created_at=now, updated_at=now, status="未核查", trashed=0, is_synthetic=0)
                c["id"] = _insert(conn, "companies", c)
                companies[c["id"]] = c
                stats["inserted"] += 1
            index_company(c)
            if not contacts:
                p = dict(company_id=c["id"], name=contact_name, title=title, channel=email,
                         channel_norm=email, source=source, checked_at=d["checked_at"], stopped=0,
                         is_synthetic=c["is_synthetic"], created_at=now, updated_at=now)
                _insert(conn, "people", p)
                people[email] = [p]
            seen.update(keys)
            seen.add("id:" + str(c["id"]))
            stats["company_ids"].append(c["id"])
        if batch_code.strip() and stats["company_ids"]:
            conn.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (batch, json.dumps(sorted(seen))))
            if not one(conn, "SELECT id FROM email_campaigns WHERE batch_code=?", (batch_code.strip(),)):
                _insert(conn, "email_campaigns", dict(name=batch_code.strip(), batch_code=batch_code.strip(),
                        created_by=who, created_at=now, updated_at=now))
    return stats


_REGIONS = {
    "America/New_York": ("US", "USA", "美国", "UNITED STATES"),
    "Europe/London": ("UK", "GB", "英国", "UNITED KINGDOM"),
    "Europe/Berlin": ("DE", "德国", "GERMANY"), "Europe/Paris": ("FR", "法国", "FRANCE"),
    "Europe/Madrid": ("ES", "西班牙", "SPAIN"), "Asia/Tokyo": ("JP", "日本", "JAPAN"),
    "America/Toronto": ("CA", "加拿大", "CANADA"), "Australia/Sydney": ("AU", "澳大利亚", "AUSTRALIA"),
    "Asia/Shanghai": ("CN", "中国", "CHINA"),
}


def _utc(value=None):
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _zone(name, day):
    if name == "UTC":
        return timezone.utc
    try:
        return ZoneInfo(name)
    except ZoneInfoNotFoundError:
        if name not in _REGIONS:
            raise UserError("本机缺少该时区数据，请核对时区") from None
    # shortcut: Windows 无 IANA 数据时按这些市场现行夏令时规则计算 09:30，规则变更需更新。
    def sunday(month, n):
        first = day.replace(month=month, day=1)
        return first + timedelta(days=(6 - first.weekday()) % 7 + 7 * (n - 1))

    if name.startswith("America/"):
        hours = -5 + (sunday(3, 2) <= day < sunday(11, 1))
    elif name.startswith("Europe/"):
        hours = int(name != "Europe/London") + (sunday(4, 0) <= day < sunday(11, 0))
    elif name == "Australia/Sydney":
        hours = 10 + (day < sunday(4, 1) or day >= sunday(10, 1))
    else:
        hours = 9 if name == "Asia/Tokyo" else 8
    return timezone(timedelta(hours=hours))


def compute_local_send_window(region_or_tz, base_utc=None, offset_days=0):
    region = (region_or_tz or "").strip()
    name = next((tz for tz, names in _REGIONS.items() if region.upper() in names),
                region if "/" in region or region == "UTC" else "America/New_York")
    if not re.fullmatch(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*", name):
        raise UserError("时区格式错误")
    base = _utc(base_utc)
    day = base.astimezone(_zone(name, base.date())).date() + timedelta(days=offset_days)
    while True:
        local = datetime.combine(day, time(9, 30), _zone(name, day))
        if day.weekday() < 5 and local >= base:
            return local.astimezone(timezone.utc).isoformat(), f"{day} 09:30 {name}", name
        day += timedelta(days=1)


def _facts(product):
    return [(i, value) for i, (field, _) in enumerate(core.FACT_PAIRS)
            if (value := core.verified(product, field))]


def match_verified_products(conn, product_lines_text="", limit=3):
    categories = {PRODUCT_LINE_CATEGORY_MAP[k] for k in re.findall(r"[A-Z]+-[A-Z]+", product_lines_text.upper())
                  if k in PRODUCT_LINE_CATEGORY_MAP}
    products = rows(conn.execute("SELECT * FROM products WHERE is_synthetic=0 ORDER BY id"))
    eligible = [p for p in products if _facts(p)]
    eligible.sort(key=lambda p: p["category"] not in categories)
    return eligible[:max(0, limit)]


def _recipient_issues(conn, company, person, email):
    issues = []
    if company.get("status") == core.STOPPED or company.get("trashed"):
        issues.append("公司已停止联系或已回收")
    if person and (person.get("stopped") or person.get("company_id") != company.get("id")):
        issues.append("联系人已停止联系或不属于该公司")
    if not _valid_email(email):
        issues.append("收件人邮箱格式不合法")
    elif one(conn, "SELECT id FROM people WHERE stopped=1 AND lower(trim(channel))=?", (email.lower(),)):
        issues.append("收件邮箱已停止联系")
    if one(conn, """SELECT e.id FROM email_events e JOIN email_sequences s ON s.id=e.sequence_id
                  WHERE s.recipient_email=? AND e.event_type IN ('bounced_hard','unsubscribed','rejected')""",
           (email.lower(),)):
        issues.append("收件邮箱有退订、拒联或硬退信记录")
    region = (company.get("region") or "").strip().upper()
    aliases = next((names for names in _REGIONS.values() if region in names), ())
    issues.extend(core.blacklist_hits(conn, [email], company.get("website"), region))
    for kind, value in conn.execute("SELECT kind,value FROM blacklist WHERE kind<>'邮箱'"):
        if kind == "国家/地区" and value.upper() in aliases:
            issues.append("国家/地区在黑名单")
        if kind == "域名" and ("." + email.split("@")[-1].lower()).endswith("." + value):
            issues.append("邮箱域名在黑名单")
    return issues


def validate_outbound_email(conn, draft, company, person=None):
    draft, company = dict(draft), dict(company)
    person = dict(person) if person else None
    email = draft.get("recipient_text") or draft.get("recipient_email") or (person or {}).get("channel") or company.get("contact_channel") or ""
    issues = _recipient_issues(conn, company, person, email)
    subject, body = draft.get("subject") or "", draft.get("body") or ""
    text = subject + "\n" + body
    if not subject.strip() or "\n" in subject or "\r" in subject or not body.strip():
        issues.append("主题或正文为空，或主题含换行")
    if draft.get("needs_recheck"):
        issues.append("产品资料已变更，须重新审核")
    if re.search(r"\{\{|\}\}|\[(?:待补|姓名|公司名称/联系方式\s*待补|业务员)", text):
        issues.append("仍有未替换占位符")
    if re.search(r"Cygnet\s+Living|Designed\s+in\s+USA|Western\s+Union|192\.168\.|127\.0\.0\.1|工厂|\bfactory\b", text, re.I):
        issues.append("含禁发词或内部地址")
    # 仅豁免固定落款中的己方联系方式，价格、来源等规则仍检查全文。
    contact = core.get_setting(conn, "sig_contact").strip()
    issues.extend(hit for hit in core.scan_public(text, ())
                  if hit not in ("邮箱", "电话号码") or not contact or hit in core.scan_public(text.replace(contact, ""), ()))
    if not re.search(r"\b(?:unsubscribe|opt[ -]out|stop|abmelden|désinscrire|darse de baja)\b|退订|配信停止", body, re.I):
        issues.append("缺少退订说明")
    own = (company.get("name") or "").strip().casefold()
    folded = _strip_template_boilerplate(conn, text).casefold()
    for row in conn.execute("SELECT name FROM companies WHERE id IS NOT ?", (company.get("id"),)):
        name = row[0].strip().casefold()
        other = folded.replace(own, " ") if own and name in own else folded
        if name not in other:
            continue
        if name and (re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", other) if name.isascii() else name in other):
            issues.append("出现其他公司名称")
            break
    return issues


# 每种语言依次为三个主题、三轮正文、退订提示、落款和与 FACT_PAIRS 对应的字段标题。
_COPY = {
    "EN": (("Knitwear for your range", "Style selection", "One last follow-up"),
           ("Would these knits suit your next collection?", "Which styles would you like to see in more detail?",
            "I'll close the loop here. If these styles fit a future brief, feel free to reply."),
           "To unsubscribe, reply STOP.", "Best regards,", "Composition|MOQ|Custom MOQ|Samples|Lead time|Sizes"),
    "DE": (("Strickmode für Ihr Sortiment", "Ihre Modellauswahl", "Letzte Rückfrage"),
           ("Passen diese Strickmodelle zu Ihrer nächsten Kollektion?", "Zu welchen Modellen wünschen Sie weitere Informationen?",
            "Dies ist meine letzte Nachfrage. Bei Interesse freue ich mich über Ihre Nachricht."),
           "Zum Abmelden antworten Sie mit STOP.", "Viele Grüße", "Material|Mindestmenge|Sonderanfertigung ab|Muster|Lieferzeit|Größen"),
    "FR": (("Mailles pour votre collection", "Sélection de modèles", "Dernier suivi"),
           ("Ces mailles conviendraient-elles à votre prochaine collection ?", "Quels modèles souhaitez-vous découvrir en détail ?",
            "Je termine ici mon suivi. Je reste à votre disposition pour un futur projet."),
           "Pour vous désinscrire, répondez STOP.", "Cordialement,", "Composition|Minimum|Minimum personnalisé|Échantillons|Délai|Tailles"),
    "ES": (("Prendas de punto", "Selección de modelos", "Último seguimiento"),
           ("¿Encajan estas prendas en su próxima colección?", "¿Sobre qué modelos le gustaría recibir más información?",
            "Con este mensaje cierro el seguimiento. Quedo a su disposición para futuros proyectos."),
           "Para darse de baja, responda STOP.", "Saludos,", "Composición|Mínimo|Mínimo personalizado|Muestras|Plazo|Tallas"),
    "JA": (("ニットのご提案", "ご希望の型について", "最後のご案内"),
           ("次のコレクションにこちらのニットはいかがでしょうか。", "詳細をご希望の型がございましたらお知らせください。",
            "今回でご案内を終了いたします。今後ご興味がございましたらご連絡ください。"),
           "配信停止をご希望の方はその旨をご返信ください。", "営業担当", "素材|最低発注数|別注最低発注数|サンプル|納期|サイズ"),
    "ZH": (("针织选款建议", "跟进选款需求", "最后一次跟进"),
           ("这些针织款是否适合贵司的下一季系列？", "您想进一步了解哪些款式？", "本次跟进到此结束。如有新的选款需求，欢迎随时联系。"),
           "如不希望继续收到邮件，请回复退订。", "顺颂商祺", "成分|起订量|定制起订量|样品条件|交期|尺码"),
}


def _signature(sig, lang):
    team = {"EN": "Sales team", "DE": "Vertriebsteam", "FR": "Équipe commerciale",
            "ES": "Equipo comercial", "JA": "", "ZH": "业务团队"}
    return "\n".join(filter(None, (_COPY[lang][3], sig["sig_name"] or team[lang], sig["sig_company"], sig["sig_contact"])))


def _strip_template_boilerplate(conn, text):
    # 只去掉末尾完整的模板块，保留主题和正文中同名的内容。
    text = text.replace("\r\n", "\n").rstrip()
    sig = core.signature(conn)
    for lang, (_, _, footer, closing, _) in _COPY.items():
        text = text.removesuffix("\n" + footer).rstrip()
        for block in (_signature(sig, lang), closing):
            if text.endswith("\n" + block):
                return text.removesuffix("\n" + block)
    return text


def create_outreach_sequence(conn, company_id, campaign_id=None, person_id=None, product_ids=None,
                             language=None, who="", base_utc=None):
    company = one(conn, "SELECT * FROM companies WHERE id=?", (company_id,))
    if not company:
        raise UserError("公司不存在")
    if campaign_id is not None and not one(conn, "SELECT id FROM email_campaigns WHERE id=? AND status='active'", (campaign_id,)):
        raise UserError("活动不存在或未启用")
    email = core.norm_contact(company["contact_channel"])
    people = core.people_of(conn, company_id)
    if person_id is not None:
        person = next((p for p in people if p["id"] == person_id), None)
        if not person:
            raise UserError("联系人不属于该公司")
    else:
        person = next((p for p in people if core.norm_contact(p["channel"]) == email and email), None)
        if not person and not _valid_email(email):
            person = next((p for p in people if _valid_email(p["channel"] or "")), None)
    if person:
        person_id, email = person["id"], core.norm_contact(person["channel"])
    problems = _recipient_issues(conn, company, person, email)
    if problems:
        raise UserError("；".join(problems))
    explicit = (language or "").strip()
    lang = (explicit or company["comm_language"] or "EN").strip().upper()
    lang = {"英语": "EN", "德语": "DE", "法语": "FR", "西班牙语": "ES", "日语": "JA", "中文": "ZH"}.get(lang, lang)
    if lang not in OUTREACH_LANGUAGES:
        if explicit:
            raise UserError("请选择支持的沟通语言")
        lang = "EN"
    products = (core._products(conn, product_ids) if product_ids else
                match_verified_products(conn, company["product_lines"] or ""))
    if product_ids and (len(products) != len(product_ids) or any(not _facts(p) or
                       (p["is_synthetic"] and not company["is_synthetic"]) for p in products)):
        raise UserError("请选择含已核实事实的有效产品")
    subjects, prompts, footer, _, labels = _COPY[lang]
    ali = core._prefer_ali(company) or re.search(r"阿里|alibaba", company["source"] or "", re.I)
    cards = []
    for product in products:
        facts = [f"{labels.split('|')[i]}: {value}" for i, value in _facts(product)]
        link = (product["ali_url" if ali else "site_url"] or "").strip()
        cards.append("\n".join(filter(None, [product["name"], " · ".join(facts), link])))
    sig = core.signature(conn)
    signature = _signature(sig, lang)
    ids = [p["id"] for p in products]
    versions = json.dumps(core._fact_versions(conn, ids))
    region = company["timezone_hint"] or company["region"]
    base = _utc(base_utc)
    windows = [compute_local_send_window(region, base, offset) for offset in (0, 4, 9)]
    now = core.now()
    with conn:
        sid = _insert(conn, "email_sequences", dict(campaign_id=campaign_id, company_id=company_id,
                      person_id=person_id, recipient_email=email, recipient_domain=_domain(email),
                      language=lang, timezone_name=windows[0][2], created_by=who, created_at=now, updated_at=now))
        for i, (when, label, _) in enumerate(windows):
            body = "\n\n".join(filter(None, [company["name"], prompts[i], *cards, sig["sig_intro"], signature, footer]))
            did = _insert(conn, "drafts", dict(company_id=company_id, product_ids=json.dumps(ids), kind="开发信",
                          body=body, recipient_contact_id=person_id, recipient_text=email, subject=subjects[i],
                          language=lang, fact_versions=versions, created_by=who, created_at=now))
            _insert(conn, "email_dispatch_queue", dict(sequence_id=sid, draft_id=did, round_no=i+1,
                    scheduled_at_utc=when, local_window_label=label, idempotency_key=f"dot-{sid}-{i+1}",
                    created_at=now, updated_at=now))
    return sid


def _sequence(conn, sid):
    seq = one(conn, "SELECT * FROM email_sequences WHERE id=?", (sid,))
    if not seq:
        raise UserError("邮件序列不存在")
    return seq


def _target(conn, seq):
    company = one(conn, "SELECT * FROM companies WHERE id=?", (seq["company_id"],))
    person = one(conn, "SELECT * FROM people WHERE id=?", (seq["person_id"],))
    return company, person


def _round(conn, seq, item, company, person):
    draft = one(conn, "SELECT * FROM drafts WHERE id=?", (item["draft_id"],))
    issues = validate_outbound_email(conn, draft, company, person)
    current = person["channel"] if person else company["contact_channel"]
    if (draft["company_id"] != seq["company_id"] or draft["recipient_contact_id"] != seq["person_id"]
            or draft["recipient_text"] != seq["recipient_email"] or core.norm_contact(current) != seq["recipient_email"]):
        issues.append("收件对象已变化，请重新生成序列")
    return dict(item, draft=draft, issues=issues)


def list_sequences(conn):
    sequences = rows(conn.execute("SELECT * FROM email_sequences ORDER BY id DESC"))
    for seq in sequences:
        company, person = _target(conn, seq)
        seq["company_name"] = company["name"]
        seq["rounds"] = [_round(conn, seq, q, company, person) for q in conn.execute(
            "SELECT * FROM email_dispatch_queue WHERE sequence_id=? ORDER BY round_no", (seq["id"],))]
    return sequences


def approve_and_queue_sequence(conn, sequence_id, who):
    with conn:
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        seq = _sequence(conn, sequence_id)
        queue = rows(conn.execute("SELECT * FROM email_dispatch_queue WHERE sequence_id=? ORDER BY round_no", (sequence_id,)))
        if seq["status"] != "draft" or [q["round_no"] for q in queue] != [1, 2, 3] or any(q["status"] != "draft" for q in queue):
            raise UserError("只能将完整的三轮待审序列入队一次")
        target = _target(conn, seq)
        problems = []
        for q in queue:
            item = _round(conn, seq, q, *target)
            if item["draft"]["status"] != "可使用":
                item["issues"].append("草稿未审核为可使用")
            if item["issues"]:
                problems.append("第%d轮：%s" % (q["round_no"], "、".join(item["issues"])))
        if problems:
            raise UserError("；".join(problems))
        now = core.now()
        _update(conn, "email_sequences", sequence_id, dict(status="approved_queued", updated_at=now))
        conn.execute("UPDATE email_dispatch_queue SET status='approved_queued', updated_at=? WHERE sequence_id=?",
                     (now, sequence_id))
        _insert(conn, "email_events", dict(sequence_id=sequence_id, company_id=seq["company_id"],
                event_type="approved_queued", actor=who, created_at=now))


def _stop(conn, seq, reason, detail, actor, queue_id=None):
    now = core.now()
    sid, cid = seq["id"], seq["company_id"]
    _insert(conn, "email_events", dict(sequence_id=sid, company_id=cid, queue_id=queue_id,
            event_type=reason, detail=detail, actor=actor, created_at=now))
    _update(conn, "email_sequences", sid, dict(status="stopped_" + reason, stop_reason=reason, updated_at=now))
    conn.execute("UPDATE email_dispatch_queue SET status='cancelled', updated_at=? "
                 "WHERE sequence_id=? AND status IN ('draft','approved_queued')", (now, sid))
    if reason == "replied":
        owner = one(conn, "SELECT owner FROM companies WHERE id=?", (cid,))["owner"]
        _insert(conn, "tasks", dict(company_id=cid, action="处理客户回复", owner=owner or core.OWNERS[0],
                created_at=now, updated_at=now))
    elif reason in ("unsubscribed", "rejected", "bounced_hard"):
        if seq["person_id"]:
            _update(conn, "people", seq["person_id"], dict(stopped=1, updated_at=now))
        elif reason != "bounced_hard":
            _update(conn, "companies", cid, dict(status=core.STOPPED, updated_at=now))


def record_email_event(conn, sequence_id, event_type, detail="", actor="", *, queue_id=None):
    if event_type not in ("replied", "unsubscribed", "rejected", "bounced_hard"):
        raise UserError("不支持的邮件事件")
    with conn:
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        seq = _sequence(conn, sequence_id)
        if not one(conn, "SELECT id FROM email_events WHERE sequence_id=? AND event_type=?", (sequence_id, event_type)):
            _stop(conn, seq, event_type, detail, actor, queue_id)


_DEFAULTS = dict(mode="mock", host="", port=465, sender_email="", sender_name="", reply_to="",
                 password_env_var="ZQ_SMTP_PASSWORD", daily_limit=30, domain_cooldown_days=14)


def get_smtp_config(conn):
    saved = json.loads(core.get_setting(conn, "outreach_smtp", "{}"))
    return {k: saved.get(k, v) for k, v in _DEFAULTS.items()}


def save_smtp_config(conn, data):
    if not isinstance(data, dict) or data.keys() - _DEFAULTS.keys():
        raise UserError("不接受明文 password、secret、token 或其他未定义字段")
    old = get_smtp_config(conn)
    config = {**old, **data}
    for key, default in _DEFAULTS.items():
        value = config[key]
        if isinstance(default, int):
            if not re.fullmatch(r"[0-9]{1,6}", str(value)):
                raise UserError("端口、限额和冷却天数必须为非负整数")
            config[key] = int(value)
        elif not isinstance(value, str) or any(ord(ch) < 32 for ch in value):
            raise UserError("发信配置须为单行文本")
        else:
            config[key] = value.strip()
    if config["mode"] not in ("mock", "smtp") or not 1 <= config["port"] <= 65535:
        raise UserError("发信模式或端口无效")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", config["password_env_var"]):
        raise UserError("请填写密码环境变量名")
    if config["mode"] == "smtp" and (not config["host"] or not config["sender_email"]):
        raise UserError("请配置 SMTP 主机和发件邮箱")
    if config["host"] and not re.fullmatch(r"[A-Za-z0-9.-]+", config["host"]):
        raise UserError("SMTP 主机格式无效")
    if any(config[k] and not _valid_email(config[k]) for k in ("sender_email", "reply_to")):
        raise UserError("发件或回复邮箱格式无效")
    if config["mode"] != old["mode"] and one(conn, "SELECT id FROM email_dispatch_queue WHERE status IN ('approved_queued','sending')"):
        raise UserError("存在已审核待发邮件，禁止切换通道")
    core.set_setting(conn, "outreach_smtp", json.dumps(config, ensure_ascii=False))
    return config


class MockSmtpTransport:
    def __init__(self, bounced_hard=False, temp_error=False):
        self.sent = []
        self.bounced_hard = bounced_hard
        self.temp_error = temp_error

    def send(self, message):
        if self.bounced_hard:
            return {"hard_bounce": True}
        if self.temp_error:
            return {"temp_error": True}
        self.sent.append(message)
        return {"accepted": True, "provider_msg_id": "mock-" + message["idempotency_key"]}


class RealSmtpTransport:
    def __init__(self, config):
        self.config = config

    def send(self, message):
        cfg = self.config
        if cfg["mode"] != "smtp":
            raise UserError("未启用 SMTP")
        password = os.environ.get(cfg["password_env_var"])
        if not password:
            raise UserError("SMTP 密码环境变量未配置")
        mail = EmailMessage()
        mail["From"] = formataddr((cfg["sender_name"], cfg["sender_email"]))
        mail["To"] = message["to"]
        mail["Subject"] = message["subject"]
        mail["Message-ID"] = "<%s@%s>" % (message["idempotency_key"], cfg["sender_email"].split("@")[1])
        if cfg["reply_to"]:
            mail["Reply-To"] = cfg["reply_to"]
        mail.set_content(message["body"])
        context = ssl.create_default_context()
        args = cfg["host"], cfg["port"]
        implicit = cfg["port"] == 465
        with (smtplib.SMTP_SSL(*args, timeout=20, context=context) if implicit else smtplib.SMTP(*args, timeout=20)) as client:
            if not implicit:
                client.starttls(context=context)
            client.login(cfg["sender_email"], password)
            try:
                client.send_message(mail)
            except smtplib.SMTPRecipientsRefused as exc:
                code = next(iter(exc.recipients.values()))[0]
                return {"hard_bounce": code >= 500, "temp_error": code < 500}
        return {"accepted": True, "provider_msg_id": str(mail["Message-ID"])}


def _today(conn, now):
    return conn.execute("SELECT count(*) FROM email_dispatch_queue WHERE status='sent_accepted' AND date(sent_at)=?",
                        (now.date().isoformat(),)).fetchone()[0]


def overview(conn):
    cfg = get_smtp_config(conn)
    counts = one(conn, """SELECT (SELECT count(*) FROM email_campaigns) AS campaigns,
        (SELECT count(*) FROM email_sequences) AS sequences,
        (SELECT count(*) FROM email_dispatch_queue WHERE status='approved_queued') AS queued,
        (SELECT count(*) FROM email_sequences WHERE status LIKE 'stopped_%') AS stopped""")
    return dict(counts, sent_today=_today(conn, _utc()), daily_limit=cfg["daily_limit"], smtp=cfg)


def _limited(conn, seq, now, cfg):
    campaign = one(conn, "SELECT * FROM email_campaigns WHERE id=?", (seq["campaign_id"],))
    sending = conn.execute("SELECT count(*) FROM email_dispatch_queue WHERE status IN ('sending','unknown')").fetchone()[0]
    if _today(conn, now) + sending >= cfg["daily_limit"]:
        return True
    days = cfg["domain_cooldown_days"]
    if campaign:
        count = conn.execute("""SELECT count(*) FROM email_dispatch_queue q JOIN email_sequences s ON s.id=q.sequence_id
            WHERE s.campaign_id=? AND (q.status='sending' OR (q.status='sent_accepted' AND date(q.sent_at)=?))""",
            (campaign["id"], now.date().isoformat())).fetchone()[0]
        if campaign["status"] != "active" or count >= campaign["daily_limit"]:
            return True
        days = max(days, campaign["domain_cooldown_days"])
    return days and one(conn, """SELECT q.id FROM email_dispatch_queue q JOIN email_sequences s ON s.id=q.sequence_id
        WHERE s.recipient_domain=? AND s.id<>? AND (q.status IN ('sending','unknown') OR
        (q.status='sent_accepted' AND julianday(q.sent_at)>julianday(?)))""",
        (seq["recipient_domain"], seq["id"], (now - timedelta(days=days)).isoformat()))


def _retry_status(conn, sid):
    # 等待发送时可能已收到退订，持写锁复核后才能重新排队。
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    return "approved_queued" if _sequence(conn, sid)["status"] == "approved_queued" else "cancelled"


def run_dispatch_tick(conn, now_utc=None, transport=None, max_send=None, db_lock=None, *, expected_mode=None):
    if db_lock is None:
        db_lock = nullcontext()
    now = _utc(now_utc)
    if max_send is not None and (type(max_send) is not int or max_send < 0):
        raise UserError("发送上限须为非负整数")
    with db_lock:
        cfg = get_smtp_config(conn)
    if expected_mode is not None and cfg["mode"] != expected_mode:
        raise UserError("通道发生变化，请刷新后重新调度")
    if transport is None:
        transport = RealSmtpTransport(cfg) if cfg["mode"] == "smtp" else MockSmtpTransport()
    real = isinstance(transport, RealSmtpTransport)
    if real and (cfg["mode"] != "smtp" or transport.config != cfg):
        raise UserError("未启用此 SMTP 配置")
    channel = "营销邮件(SMTP)" if real else "营销邮件(模拟)"
    result = dict(sent=0, cancelled=0, deferred=0, bounced_hard=0, failed=0)
    # 迟发时按前轮实际接受日期顺延，避免积压时连续发送三封。
    with db_lock:
        due = rows(conn.execute("""SELECT q.* FROM email_dispatch_queue q JOIN email_sequences s ON s.id=q.sequence_id
        WHERE q.status='approved_queued' AND s.status='approved_queued' AND julianday(q.scheduled_at_utc)<=julianday(?)
        AND NOT EXISTS (SELECT 1 FROM email_dispatch_queue p WHERE p.sequence_id=q.sequence_id
                        AND p.round_no<q.round_no AND (p.status<>'sent_accepted' OR
                        julianday(date(?))-julianday(date(p.sent_at)) <
                        julianday(date(q.scheduled_at_utc))-julianday(date(p.scheduled_at_utc))))
        ORDER BY q.scheduled_at_utc,q.id""", (now.isoformat(), now.isoformat())))
    for q in due:
        if max_send is not None and result["sent"] >= max_send:
            break
        sid, qid = q["sequence_id"], q["id"]
        with db_lock, conn:
            if not conn.in_transaction:
                conn.execute("BEGIN IMMEDIATE")
            if get_smtp_config(conn) != cfg:
                raise UserError("发送配置发生变化，请刷新后重新调度")
            seq = _sequence(conn, sid)
            if seq["status"] != "approved_queued" or not one(conn,
                    "SELECT id FROM email_dispatch_queue WHERE id=? AND status='approved_queued'", (qid,)):
                continue
            company, person = _target(conn, seq)
            item = _round(conn, seq, q, company, person)
            draft = item["draft"]
            if draft["status"] != "可使用" or item["issues"] or (real and company["is_synthetic"]):
                _stop(conn, seq, "blocked", "；".join(item["issues"]) or "草稿不可用或为合成客户", channel, qid)
                result["cancelled"] += 1
                continue
            if _limited(conn, seq, now, cfg):
                result["deferred"] += 1
                continue
            # 发送前提交占用。进程中断或回执不确定时留给人工核对，禁止自动重发。
            conn.execute("UPDATE email_dispatch_queue SET status='sending',attempt_count=attempt_count+1,updated_at=? WHERE id=?",
                         (core.now(), qid))
        message = dict(to=seq["recipient_email"], subject=draft["subject"], body=draft["body"],
                       idempotency_key=q["idempotency_key"])
        try:
            receipt = transport.send(message)
        except UserError:
            with db_lock, conn:
                _update(conn, "email_dispatch_queue", qid, dict(status=_retry_status(conn, sid), last_error="请检查 SMTP 配置"))
            raise
        except (OSError, smtplib.SMTPException):
            receipt = {}
        with db_lock, conn:
            stamp = core.now()
            update = dict(updated_at=stamp, last_error=None)
            if receipt.get("hard_bounce"):
                _update(conn, "email_dispatch_queue", qid, dict(update, status="bounced_hard", last_error="硬退信"))
                record_email_event(conn, sid, "bounced_hard", actor=channel, queue_id=qid)
                result["bounced_hard"] += 1
                continue
            if receipt.get("accepted"):
                update.update(status="sent_accepted", sent_at=now.isoformat(), provider_msg_id=receipt.get("provider_msg_id"))
                _insert(conn, "contact_logs", dict(company_id=seq["company_id"], draft_id=q["draft_id"],
                        person_id=seq["person_id"], channel=channel, contacted_at=now.isoformat(),
                        result="发送服务已接受(Round %d)" % q["round_no"], recorded_by=channel, created_at=stamp))
                result["sent"] += 1
            elif receipt.get("temp_error"):
                update.update(status=_retry_status(conn, sid), last_error="临时错误")
                result["failed"] += 1
            else:
                update.update(status="unknown", last_error="发送结果不明，请人工核对")
                result["failed"] += 1
            _update(conn, "email_dispatch_queue", qid, update)
    return result
