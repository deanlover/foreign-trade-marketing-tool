"""Render one D09 batch from a single SQLite read snapshot."""
from collections import Counter
from hashlib import sha256
from html import escape
import json
import re

from d09_collect import ACTOR, _cancelled_at, _check_db, _check_task_id, _valid_result, registered_products
from llm import _PRODUCT_LABELS


STATES = {
    "success": ("采集成功", "逐项核对来源和规格，再决定是否采用。"),
    "failed": ("失败", "核对失败环节，条件恢复后用原任务号重试。"),
    "rejected": ("受阻", "核对该款已登记的来源和页面内容。"),
    "cancelled": ("已取消", "保留已取得的原文和本次回执。"),
    "needs_reconciliation": ("待对账", "按任务、款号和回执核对已有记录，再决定如何继续。"),
    "in_progress": ("在途或待续", "查原任务进度；遇到中断，用原任务号继续。"),
    "not_started": ("未开始", "用原任务号继续处理本款。"),
    "terminal": ("已有人工作业结果", "由业务员核对已保存的候选处置记录。"),
}


def _object(raw):
    try:
        item = json.loads(raw or "{}")
        return item if isinstance(item, dict) else {}
    except (TypeError, ValueError):
        return {}


def receipt_matches(receipt, task, sample, product, iid):
    """An attempted read may have no title yet. A linked candidate must have one."""
    if not isinstance(receipt, dict) or type(receipt.get("import_id")) is not type(iid):
        return False
    if iid is not None or receipt.get("title"):
        if receipt.get("title") != product["title"]:
            return False
    url = product["public_page"]
    return all(receipt.get(k) == v for k, v in {
        "task_id": task, "sample_id": sample, "url": url, "start_url": url, "actor": ACTOR,
        "source_id": product["source_id"], "style": product["public_style"], "import_id": iid}.items())


def bound_candidate_row(conn, task, sample, product, iid, receipt):
    if type(iid) is not int or not receipt_matches(receipt, task, sample, product, iid):
        return None
    if receipt.get("body_sha256") != product["archive_sha256"]:
        return None
    row = conn.execute("""SELECT status,parsed_by,result_json,raw_text FROM imports
        WHERE id=? AND kind='产品' AND created_by=? AND page_url=?
        AND json_extract(CASE WHEN json_valid(payload_json) THEN payload_json END,'$.task_id')=?
        AND json_extract(payload_json,'$.sample_id')=? AND json_extract(payload_json,'$.source_id')=?
        AND json_extract(payload_json,'$.public_style')=? AND json_extract(payload_json,'$.body_sha256')=?""",
        (iid, ACTOR, product["public_page"], task, sample, product["source_id"], product["public_style"],
         receipt.get("body_sha256"))).fetchone()
    if row is None:
        return None
    from candidate_versions import version_for_import
    version = version_for_import(conn, iid)
    if (not version or version["style"] != product["public_style"] or version["source_id"] != product["source_id"]
            or version["slug"] != product["slug"] or version["source_ref"] != product["public_page"]
            or version["revision"] != "HTML-SHA256-" + product["archive_sha256"]
            or version["body_sha256"] != sha256(row[3].encode("utf8")).hexdigest()):
        return None
    return row


def _candidate(conn, task, sample, product, iid, receipt):
    row = bound_candidate_row(conn, task, sample, product, iid, receipt)
    if not row:
        return None
    state, method, raw_result, raw_text = row
    parsed = _object(raw_result)
    evidence = parsed.get("field_evidence")
    pending = {}
    if isinstance(evidence, dict):
        for key in _PRODUCT_LABELS:
            fact = evidence.get(key)
            if not isinstance(fact, dict):
                pending[key] = "缺少字段依据。"
            elif fact.get("state") != "present" or "待核" in str(fact.get("reason", "")):
                pending[key] = fact.get("reason") or "核对字段依据。"
        for note in str(parsed.get("notes", "")).splitlines():
            if note.startswith("定制起订量：来源选项") and "待核" in note:
                pending["moq_custom"] = note
    fragment = "；".join(f"L{i} {line[:150]}" for i, line in enumerate((raw_text or "").splitlines(), 1)
                        if line.startswith(("Product title:", "specs.material:")))[:340]
    verified_result = bool(receipt.get("title") and receipt.get("body_sha256") and _valid_result(parsed, receipt)
                           and parsed.get("code") == product["public_style"] and method == "本地规则")
    return dict(import_id=iid, candidate_status=state, parsed_by=method or "",
                pending_keys=list(pending), pending_fields=[_PRODUCT_LABELS[k][0] for k in pending],
                pending_reasons=pending,
                fragment=fragment, verified_result=verified_result)


def build_report(conn, task_id, previous=None):
    """Read the current eight sources. Optional previous receipts describe this invocation only."""
    _check_db(conn)
    _check_task_id(task_id)
    products = registered_products()
    prior = {(p["sample_id"], p["url"]): p for p in previous or []
             if isinstance(p, dict) and p.get("sample_id") in products and p.get("task_id") == task_id
             and p.get("actor") == ACTOR and p.get("start_url") == p.get("url")}
    conn.execute("BEGIN")
    try:
        cancelled = bool(_cancelled_at(conn, task_id))
        tables = {r[0] for r in conn.execute("""SELECT name FROM sqlite_master WHERE type='table'
            AND name IN ('imports','d09_collection_receipts')""")}
        saved = list(conn.execute("""SELECT sample_id,target_sha256,import_id,receipt_json
            FROM d09_collection_receipts WHERE task_id=?""", (task_id,))) if "d09_collection_receipts" in tables else []
        observed = conn.execute("""SELECT DISTINCT json_extract(payload_json,'$.sample_id'),page_url FROM imports
            WHERE kind='产品' AND created_by=?
            AND json_extract(CASE WHEN json_valid(payload_json) THEN payload_json END,'$.task_id')=?""",
            (ACTOR,task_id)) if "imports" in tables else ()
        observed_sources = {(pc,url) for pc,url in observed}
        by_target = {(pc, target): (iid, raw) for pc, target, iid, raw in saved}
        rows = []
        for sample, product in products.items():
            url = product["public_page"]
            target = sha256(url.encode()).hexdigest()
            entry = by_target.get((sample, target))
            row = dict(sample_id=sample, style=product["public_style"], source_id=product["source_id"], url=url,
                       title=product["title"], status="cancelled" if cancelled else "not_started", import_id=None,
                       reason="任务已取消，本款尚未派发。" if cancelled else "本款尚无登记地址的处理回执。",
                       receipt_ref=f"{task_id}/{sample}/{target[:12]}", recorded_at="", body_sha256="",
                       parsed_by="", parser_version="", candidate_status="", fragment="", pending_fields=[], pending_keys=[],
                       pending_reasons={},
                       stage="", reason_code="", reused=None, recovered=False,
                       other_attempts=sum(pc == sample and key != target for pc, key, _, _ in saved))
            if entry:
                iid, raw = entry
                receipt = _object(raw)
                valid = receipt_matches(receipt, task_id, sample, product, iid)
                if valid:
                    status = receipt.get("status")
                    row["status"] = "in_progress" if status in ("reading", "parsing", "in_flight") else status
                    for k in ("reason","recorded_at","body_sha256","parser_version","stage","reason_code"):
                        row[k] = receipt.get(k) or ""
                    candidate = _candidate(conn, task_id, sample, product, iid, receipt) if iid else None
                    if candidate:
                        row.update(candidate)
                    if row["status"] not in STATES or (iid and not candidate) or (
                            status == "success" and not (candidate and candidate["verified_result"] and candidate["parsed_by"])):
                        valid = False
                if not valid:
                    row.update(status="needs_reconciliation", reason="回执、候选或来源绑定不齐，请核对原记录。")
            elif (sample, url) in observed_sources:
                row.update(status="needs_reconciliation", reason="本任务有该款原文记录，尚未找到绑定回执，请先对账。")
            old = prior.get((sample, url), {})
            if previous is not None and row["status"] == "success":
                row["reused"] = bool(old.get("status") == "success" and old.get("import_id") == row["import_id"]
                                     and old.get("body_sha256") == row["body_sha256"])
                row["recovered"] = old.get("status") in ("failed", "reading", "parsing")
            row["next_step"] = STATES[row["status"]][1]
            if row["status"] == "success" and row["candidate_status"] in ("已入库", "放弃"):
                row["next_step"] = "已有人工处置结果，可查该候选的操作记录。"
            if cancelled and row["status"] == "failed":
                row["next_step"] = "保留失败原因；本任务已取消，需要继续时重新安排。"
            rows.append(row)
    finally:
        conn.rollback()
    counts = dict.fromkeys(STATES, 0)
    counts.update(Counter(row["status"] for row in rows))
    state = "cancelled" if cancelled else "completed" if counts["success"] == len(rows) else "active"
    return dict(task_id=task_id, task_status=state, counts=counts, rows=rows,
                reused_count=sum(r["reused"] is True for r in rows) if previous is not None else None)


def _md(text):
    return re.sub(r"([\\|\`*\[\]~])", r"\\\1", escape(str(text), quote=False)).replace("\n", " ")


def render_markdown(report):
    phase = {"cancelled":"已取消","completed":"已完整采集","active":"未完成"}[report["task_status"]]
    lines = [f"# 八款产品采集回执 · {_md(report['task_id'])}", "", f"任务{phase}。"
             + "、".join(f"{STATES[k][0]} {v} 款" for k,v in report["counts"].items() if v) + "。"]
    if report["reused_count"] is not None:
        lines.append(f"本次沿用先前成功候选 {report['reused_count']} 款，已计入各款结果。")
    else:
        lines.append("本回执展示已保存结果。此次查看无法追溯每一次重复执行。")
    lines += ["", "| 样本与公开款号 | 采集结果 | 候选与处置 | 待核字段及下一步 |",
              "| --- | --- | --- | --- |"]
    for row in report["rows"]:
        cand = f"#{row['import_id']} · {row['candidate_status']}" if row["import_id"] else "无已绑定候选"
        if row["import_id"] and not row["parsed_by"]:
            cand += " · 仅原文"
        if row["reused"]:
            cand += " · 沿用原 ID"
        elif row["recovered"]:
            cand += " · 本次恢复"
        pending = "、".join(row["pending_fields"])
        lines.append("| " + " | ".join(map(_md, [row["sample_id"]+" · "+row["style"], STATES[row["status"]][0],
                             cand, (pending+"。 " if pending else "")+row["next_step"]])) + " |")
    lines += ["", "## 逐款来源与回执", ""]
    for r in report["rows"]:
        lines += [f"### {r['sample_id']} · {_md(r['title'])}", "",
                  f"登记来源 {_md(r['source_id'])} · {_md(r['url'])}",
                  "", _md(r["reason"])]
        if r["other_attempts"]: lines.append(f"另有 {r['other_attempts']} 条本任务其他起始地址回执，另计于来源范围校验。")
        if r["fragment"]: lines += ["","候选原文片段　"+_md(r["fragment"])]
        if r["body_sha256"]: lines += ["","页面指纹　"+_md(r["body_sha256"])]
        if r["stage"]:
            stage_cn = {"read":"读取","parse":"解析","save":"写入核对"}.get(r["stage"],r["stage"])
            lines += ["","记录环节　"+_md(stage_cn)+(" · "+_md(r["reason_code"]) if r["reason_code"] else "")]
        if r["parsed_by"] or r["parser_version"]:
            lines += ["","解析方式　"+_md(r["parsed_by"] or "尚无解析结果")
                      +"。解析版本　"+_md(r["parser_version"] or "原回执未记录")+"。"]
        conditional = [_md(_PRODUCT_LABELS[k][0]+" · "+reason) for k,reason in r["pending_reasons"].items()
                       if k in ("sample_terms","lead_time","moq_custom") and ("来源估时" in reason or "服务适用范围" in reason)]
        if conditional: lines += ["","业务条件　"+"　".join(conditional)]
        if r["recorded_at"]: lines += ["","回执定位　"+_md(r["receipt_ref"])+" · "+_md(r["recorded_at"])]
        lines.append("")
    return "\n".join(lines)
