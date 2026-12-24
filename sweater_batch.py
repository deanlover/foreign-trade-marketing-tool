"""Employee-selected batches of registered public-page archives in the marketing database."""
import re
from hashlib import sha256

import core
import d09_collect as collect
import d09_report as reports

OPERATORS = (*core.OWNERS, "Dean")


def _validate_id(task_id):
    if not isinstance(task_id, str) or not re.fullmatch(r"D09-[0-9a-f]{32}", task_id):
        raise core.UserError("请选择已登记的产品采集任务")


def _has_tasks(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='d09_tasks'").fetchone()


def _require_task(conn, task_id):
    collect._check_db(conn)
    _validate_id(task_id)
    if not _has_tasks(conn) or not conn.execute("SELECT 1 FROM d09_tasks WHERE task_id=?", (task_id,)).fetchone():
        raise core.UserError("未找到这个已登记的采集任务")


def list_tasks(conn, employee=None):
    collect._check_db(conn)
    if employee is not None and employee not in OPERATORS:
        raise PermissionError("此员工无权查看任务")
    if not _has_tasks(conn):
        return []
    sql = "SELECT task_id,created_at,created_by FROM d09_tasks"
    clause, args = ("", ()) if employee is None else (" WHERE created_by=?", (employee,))
    return core.rows(conn.execute(sql + clause + " ORDER BY created_at DESC,rowid DESC", args))


def require_task_owner(conn, task_id, employee):
    collect._check_db(conn)
    _validate_id(task_id)
    if (employee not in OPERATORS or not _has_tasks(conn)
            or not conn.execute("SELECT 1 FROM d09_tasks WHERE task_id=? AND created_by=?", (task_id, employee)).fetchone()):
        raise PermissionError("此员工无权访问该任务")


def create_task(conn, task_id, employee):
    collect._check_db(conn)
    _validate_id(task_id)
    if employee not in OPERATORS:
        raise core.UserError("请选择负责本批资料的业务员")
    with collect._write(conn):
        conn.execute("""CREATE TABLE IF NOT EXISTS d09_tasks (
            task_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, created_by TEXT NOT NULL)""")
        conn.execute("INSERT INTO d09_tasks VALUES (?,?,?) ON CONFLICT(task_id) DO NOTHING",
                     (task_id, core.now(), employee))
        saved = conn.execute("SELECT created_by FROM d09_tasks WHERE task_id=?", (task_id,)).fetchone()
        if saved[0] != employee:
            raise PermissionError("此员工无权访问该任务")
    return task_id


def run(conn, task_id):
    _require_task(conn, task_id)
    previous = collect.receipts(conn, task_id)
    products = {p["public_page"]: p for p in collect.registered_products().values()}
    def archived(url):
        p = products[url]
        path = collect.ARCHIVES / (p["sample_id"] + ".html")
        if path.resolve() != path or path.stat().st_size > collect.MAX_BODY:
            raise OSError("登记页面留档位置或大小异常")
        body = path.read_bytes()
        if sha256(body).hexdigest() != p["archive_sha256"]:
            raise OSError("登记页面留档与记录指纹不符")
        return {"url": url, "status": 200, "body": body}
    if collect.task_status(conn, task_id) not in ("completed", "cancelled"):
        collect.collect_batch(conn, task_id, archived)
    return reports.build_report(conn, task_id, previous)


def report(conn, task_id):
    _require_task(conn, task_id)
    return reports.build_report(conn, task_id)


def cancel(conn, task_id):
    _require_task(conn, task_id)
    collect.cancel_task(conn, task_id)
    return reports.build_report(conn, task_id)


def visible_candidates(conn, rows, employee, id_key="id"):
    """Read ordinary IDs in batches; verify each owned capture against its archived evidence."""
    if employee not in OPERATORS:
        return []
    collect._check_db(conn)
    tables = {row[0] for row in conn.execute("""SELECT name FROM sqlite_master WHERE type='table'
        AND name IN ('d09_collection_receipts','d09_tasks','candidate_version_inputs')""")}
    ids = list(dict.fromkeys(row[id_key] for row in rows if type(row.get(id_key)) is int))
    selects = ["i.id", "i.created_by", "v.version_id" if "candidate_version_inputs" in tables else "NULL"]
    joins = ["LEFT JOIN candidate_version_inputs v ON v.import_id=i.id"] if "candidate_version_inputs" in tables else []
    if "d09_collection_receipts" in tables:
        joins.append("LEFT JOIN d09_collection_receipts r ON r.import_id=i.id")
        selects.extend(("r.task_id","r.sample_id","r.target_sha256","r.receipt_json"))
        if "d09_tasks" in tables:
            joins.append("LEFT JOIN d09_tasks t ON t.task_id=r.task_id")
            selects.append("t.created_by")
        else:
            selects.append("NULL")
    else:
        selects.extend(["NULL"]*5)
    sql = "SELECT "+",".join(selects)+" FROM imports i "+" ".join(joins)+" WHERE i.id IN "
    visible = set()
    products = None
    for start in range(0, len(ids), 400):
        chunk = ids[start:start+400]
        marker = "("+",".join("?" for _ in chunk)+")"
        for iid, actor, version, task, sample, target, raw, owner in conn.execute(sql+marker, chunk):
            if actor != collect.ACTOR and task is None and version is None:
                visible.add(iid)
            elif owner == employee:
                if products is None:
                    products = collect.registered_products()
                product = products.get(sample)
                if product and target == sha256(product["public_page"].encode()).hexdigest() and reports.bound_candidate_row(
                        conn, task, sample, product, iid, reports._object(raw)) is not None:
                    visible.add(iid)
    return [row for row in rows if row.get(id_key) in visible]


def employee_can_read_candidate(conn, import_id, employee):
    return bool(visible_candidates(conn, [{"id": import_id}], employee))


def managed_candidate(conn, imp):
    """Check the same receipt binding used for the employee report, within the caller's transaction."""
    if imp["created_by"] != collect.ACTOR:
        return None
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='d09_collection_receipts'").fetchone():
        entry = conn.execute("""SELECT task_id,sample_id,target_sha256,receipt_json
            FROM d09_collection_receipts WHERE import_id=?""", (imp["id"],)).fetchone()
        if entry and _has_tasks(conn) and conn.execute("SELECT 1 FROM d09_tasks WHERE task_id=?", (entry[0],)).fetchone():
            task_id, sample, target, raw = entry
            product = collect.registered_products().get(sample)
            receipt = reports._object(raw)
            if (product and target == sha256(product["public_page"].encode()).hexdigest()
                    and receipt.get("body_sha256") == product["archive_sha256"]
                    and reports.receipt_matches(receipt, task_id, sample, product, imp["id"])):
                candidate = reports._candidate(conn, task_id, sample, product, imp["id"], receipt)
                if candidate and receipt.get("status") == "success" and not candidate["verified_result"]:
                    return "needs_reconciliation"
                if candidate:
                    return receipt.get("status") or "needs_reconciliation"
    return "needs_reconciliation"
