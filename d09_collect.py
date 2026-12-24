"""Collect the eight registered product sources with per-task receipts."""
import hashlib
import json
import errno
import os
import threading
from contextlib import contextmanager
from functools import cache
from pathlib import Path
import re
from urllib.parse import urljoin, urlsplit

import core
import llm
from d09_page import AccessPage, IncompletePage, extract_product

ROOT = Path(__file__).resolve().parent
ARCHIVES = ROOT / "sweater_sources"
ACTOR = "登记产品采集"
MAX_BODY = 2 * 1024 * 1024


def _pinned_json(path, digest):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("D09 登记资料指纹变化，先核实来源")
    return json.loads(raw)


def registered_products():
    return _pinned_json(ARCHIVES / "registry.json", "929d665da5e876bf643a33c47061b87b56902e0da7285148b52d5a763d386b36")


def _check_db(conn):
    files = conn.execute("PRAGMA database_list").fetchall()
    if any(row[1] not in ("main", "temp") for row in files):
        raise ValueError("D09 工作库不能附加其他资料库")
    filename = next(row[2] for row in files if row[1] == "main")
    path = Path(filename).resolve() if filename else None
    expected = ROOT / "data" / "marketing.db"
    if path != expected or expected.resolve() != expected or expected.stat().st_nlink != 1:
        raise ValueError("登记采集只使用当前营销工具的业务数据库")
    if conn.in_transaction:
        raise ValueError("D09 采集需要空闲的独立库连接")
    return path


def _schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS d09_collection_receipts (
        task_id TEXT NOT NULL, sample_id TEXT NOT NULL, target_sha256 TEXT NOT NULL,
        import_id INTEGER UNIQUE REFERENCES imports(id), receipt_json TEXT NOT NULL,
        PRIMARY KEY(task_id, sample_id, target_sha256))""")


def receipts(conn, task_id):
    _check_db(conn)
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='d09_collection_receipts' AND type='table'").fetchone():
        return []
    return [json.loads(r[0]) for r in conn.execute(
        "SELECT receipt_json FROM d09_collection_receipts WHERE task_id=? ORDER BY rowid", (task_id,))]


def _audit_url(url):
    # Refused inputs may contain credentials, query values or fragments; the digest retains exact attempt identity.
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        if parts.username is None and parts.password is None and not parts.query and not parts.fragment:
            return url[:1200]
        host = parts.netloc.rsplit("@", 1)[-1]
        return (f"{parts.scheme}://{host}{parts.path}" + ("?[redacted]" if parts.query else "")
                + ("#[redacted]" if parts.fragment else ""))[:1200]
    except ValueError:
        return "[invalid URL]"


class _Rejected(ValueError):
    def __init__(self, reason, code="source_rejected"):
        super().__init__(reason)
        self.code = code


class _ReadFailure(OSError):
    def __init__(self, reason, code):
        super().__init__(reason)
        self.code = code


class _CollectTransaction:
    """Existing core helpers use 'with conn'. Their writes share our outer SQLite transaction here."""
    def __init__(self, conn):
        self.execute = conn.execute

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _read_one(product, url, transport, record):
    if product is None or url != product["public_page"]:
        raise _Rejected("登记范围之外，已在请求前拒绝")
    record["requests"].append(url)
    try:
        reply = transport(url)
    except TimeoutError:
        raise _ReadFailure("读取超时，可重新读取", "timeout") from None
    except Exception:
        raise _ReadFailure("传输失败，未取得完整响应", "transport_error") from None
    if not isinstance(reply, dict) or type(reply.get("status")) is not int or "url" not in reply:
        raise _ReadFailure("单跳传输没有返回可核验的响应", "invalid_response")
    if reply["url"] != url:
        raise _Rejected("响应地址未与本次请求相符，禁止接收已经代跳的结果")
    code = reply["status"]
    record["http_status"] = code
    if 300 <= code < 400:
        location = reply.get("location")
        if not isinstance(location, str) or not location:
            raise _Rejected("重定向缺少有效地址")
        try:
            destination = urljoin(url, location)
        except ValueError:
            raise _Rejected("重定向地址无效") from None
        record["redirect_to"] = _audit_url(destination)
        if destination != url:
            raise _Rejected("重定向目标不属于本款精确登记地址，已在下一跳请求前拒绝")
        # There is only one authorized URL per style, so any permissible redirect is a loop.
        raise _Rejected("重定向返回同款原地址，已在重复请求前停止循环")
    if code in (401, 403):
        raise _Rejected(f"页面要求授权或拒绝访问（HTTP {code}）", "access_required")
    if code == 206 or reply.get("truncated") is True or reply.get("complete") is False:
        raise _ReadFailure("本次只取得部分正文，可重新读取", "truncated")
    if code != 200:
        raise _ReadFailure(f"页面响应 HTTP {code}", "http_error")
    body = reply.get("body")
    if body is None or body == b"":
        raise _ReadFailure("响应正文为空", "empty_body")
    if not isinstance(body, bytes):
        raise _ReadFailure("响应缺少可核验的正文字节", "invalid_response")
    if len(body) > MAX_BODY:
        raise _ReadFailure("响应正文超过本批读取上限", "oversized_body")
    if not body.strip():
        raise _ReadFailure("响应正文为空白", "empty_body")
    if "content_length" in reply and (type(reply["content_length"]) is not int or reply["content_length"] != len(body)):
        raise _ReadFailure("传输声明长度与实收正文不一致", "truncated")
    record["body_sha256"] = hashlib.sha256(body).hexdigest()
    try:
        page = extract_product(body.decode("utf-8-sig"), product)
    except UnicodeDecodeError:
        raise _ReadFailure("正文编码无法完整解读", "invalid_encoding") from None
    except IncompletePage as exc:
        raise _ReadFailure(str(exc), "truncated") from None
    except AccessPage as exc:
        raise _Rejected(str(exc), "access_required") from None
    except ValueError as exc:
        raise _Rejected("产品正文或归属未核实：" + str(exc), "invalid_page") from None
    record.update(title=page["title"], identity_basis=page["identity_basis"],
                  ignored_page_fields=page.get("ignored_page_fields", []))
    return page


def _raw_candidate(conn, product, page, record):
    normalized = "\n".join([
        "Sample: " + product["sample_id"], "Style: " + product["public_style"],
        "Source ID: " + product["source_id"], "Slug: " + product["slug"],
        product["public_page"], "Source revision: HTML-SHA256-" + record["body_sha256"], page["body"],
    ])
    payload = {k: product[k] for k in ("sample_id", "public_style", "source_id", "slug", "public_page")}
    payload.update(task_id=record["task_id"], body_sha256=record["body_sha256"], identity_basis=page["identity_basis"])
    return core.create_import(_CollectTransaction(conn), {"kind": "产品", "source": "独立站", "raw_text": normalized,
                              "page_url": product["public_page"], "by": ACTOR, "payload": payload},
                              version_registry=registered_products())


@contextmanager
def _write(conn):
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


_TRANSIENT_LOCKS = set()
_THREAD_LOCK = threading.Lock()


@contextmanager
def _source_lock(db, key):
    """A dead worker releases its OS lock, even when its SQLite 'parsing' receipt survives."""
    if db is None:
        with _THREAD_LOCK:
            acquired = key not in _TRANSIENT_LOCKS
            if acquired:
                _TRANSIENT_LOCKS.add(key)
        try:
            yield acquired
        finally:
            if acquired:
                with _THREAD_LOCK:
                    _TRANSIENT_LOCKS.remove(key)
        return
    lock_dir = db.parent / (db.name + ".locks")
    if lock_dir.resolve() != lock_dir:
        raise ValueError("采集任务锁目录改变")
    lock_dir.mkdir(exist_ok=True)
    name = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    lock_file = lock_dir / name
    if lock_file.resolve() != lock_file:
        raise ValueError("采集任务锁路径改变")
    with lock_file.open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            yield False
        else:
            yield True


def _stored(conn, key):
    row = conn.execute("SELECT receipt_json FROM d09_collection_receipts "
                       "WHERE task_id=? AND sample_id=? AND target_sha256=?", key).fetchone()
    return json.loads(row[0]) if row else None


def _save(conn, key, record, status, reason):
    record.update(status=status, reason=reason, recorded_at=core.now())
    data = (*key, record["import_id"], json.dumps(record, ensure_ascii=False))
    conn.execute("""INSERT INTO d09_collection_receipts VALUES (?,?,?,?,?)
        ON CONFLICT(task_id,sample_id,target_sha256) DO UPDATE SET
        receipt_json=excluded.receipt_json, import_id=excluded.import_id""", data)
    return record


@cache
def _parser_version():
    return "llm.py/sha256:" + hashlib.sha256(Path(llm.__file__).read_bytes()).hexdigest()


def _valid_result(result, record):
    if not isinstance(result, dict) or result.get("name") != record["title"] or not record["title"]:
        return False
    evidence = result.get("field_evidence")
    if not isinstance(evidence, dict):
        return False
    for field in llm._PRODUCT_LABELS:
        value, fact = result.get(field), evidence.get(field)
        if not isinstance(value, str) or not isinstance(fact, dict) or fact.get("value") != value:
            return False
        if fact.get("revision") != "HTML-SHA256-" + record["body_sha256"] or not fact.get("locator"):
            return False
        if value:
            if fact.get("state") != "present" or not fact.get("line_start") or not fact.get("cite"):
                return False
        elif fact.get("state") not in {"missing", "blank", "invalid", "conflict"} or not fact.get("reason"):
            return False
    return True


def _check_task_id(task_id):
    if not isinstance(task_id, str) or not re.fullmatch(r"[\w.-]{1,120}", task_id):
        raise ValueError("需提供本地任务编号")


def _cancelled_at(conn, task_id):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='d09_cancelled_tasks'").fetchone():
        return None
    row = conn.execute("SELECT cancelled_at FROM d09_cancelled_tasks WHERE task_id=?", (task_id,)).fetchone()
    return row[0] if row else None


def _completed(conn, task_id):
    return conn.execute("""SELECT count(DISTINCT sample_id) FROM d09_collection_receipts
        WHERE task_id=? AND import_id IS NOT NULL AND json_extract(receipt_json,'$.status')='success'""",
                        (task_id,)).fetchone()[0] == 8


def task_status(conn, task_id):
    _check_db(conn)
    _check_task_id(task_id)
    if _cancelled_at(conn, task_id):
        return "cancelled"
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='d09_collection_receipts'").fetchone():
        if _completed(conn, task_id):
            return "completed"
    return "active"


def cancel_task(conn, task_id):
    _check_db(conn)
    _check_task_id(task_id)
    _schema(conn)
    with _write(conn):
        stopped = _cancelled_at(conn, task_id)
        if stopped:
            return dict(task_id=task_id, status="cancelled", cancelled_at=stopped)
        if _completed(conn, task_id):
            return dict(task_id=task_id, status="completed", cancelled_at=None)
        conn.execute("CREATE TABLE IF NOT EXISTS d09_cancelled_tasks (task_id TEXT PRIMARY KEY, cancelled_at TEXT NOT NULL)")
        stopped = core.now()
        conn.execute("INSERT INTO d09_cancelled_tasks VALUES (?,?)", (task_id, stopped))
        records = conn.execute("""SELECT sample_id,target_sha256,receipt_json FROM d09_collection_receipts
            WHERE task_id=? AND json_extract(receipt_json,'$.status') IN ('reading','parsing')""",
                               (task_id,)).fetchall()
        for sample, target, raw in records:
            _save(conn, (task_id, sample, target), json.loads(raw), "cancelled", "任务已取消，保留已有候选和记录")
        return dict(task_id=task_id, status="cancelled", cancelled_at=stopped)


_FINAL = {"success", "rejected", "cancelled", "terminal", "needs_reconciliation"}


def _stopped(conn, key, fallback):
    stored = _stored(conn, key)
    if stored and stored["status"] in _FINAL:
        return stored
    if _cancelled_at(conn, key[0]):
        if stored and stored["status"] == "failed":
            return stored
        return dict(stored or fallback, status="cancelled", reason="任务已取消")
    return None


def _snapshot(row):
    return hashlib.sha256(json.dumps(dict(row), ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _protected_candidate(conn, key, record):
    row = conn.execute("SELECT * FROM imports WHERE id=?", (record["import_id"],)).fetchone()
    if row and (row["status"] != "待核" or row["result_json"] is not None):
        return _save(conn, key, record, "terminal", "候选已由其他操作处理，保留已有状态和结果")
    if row is None or _snapshot(row) != record.get("candidate_before_parse_sha256"):
        return _save(conn, key, record, "needs_reconciliation", "候选或原始依据发生变化，须核对后续处理")
    return None


def collect_one(conn, task_id, sample_id, target_url, transport):
    _check_task_id(task_id)
    if not isinstance(sample_id, str) or not isinstance(target_url, str):
        raise ValueError("需要来源编号和待核地址")
    db = _check_db(conn)
    product = registered_products().get(sample_id)
    _schema(conn)
    key = (task_id, sample_id, hashlib.sha256(target_url.encode("utf-8")).hexdigest())
    record = {"task_id": task_id, "sample_id": sample_id, "actor": ACTOR,
              "style": product["public_style"] if product else "", "source_id": product["source_id"] if product else "",
              "url": product["public_page"] if product else "", "start_url": _audit_url(target_url),
              "requests": [], "http_status": None, "redirect_to": "", "body_sha256": "",
              "title": "", "identity_basis": "", "import_id": None, "stage": "read", "reason_code": ""}
    stopped = _stopped(conn, key, record)
    if stopped:
        return stopped
    with _source_lock(db, key) as acquired:
        with _write(conn):
            stopped = _stopped(conn, key, record)
            if stopped:
                return stopped
            prior = _stored(conn, key)
            if not acquired:
                return dict(prior or record, status="in_flight", reason="同一来源的读取或解析仍在进行")
            if prior and prior["import_id"] is not None:
                record = prior
            else:
                if product and target_url == product["public_page"]:
                    orphans = conn.execute("""SELECT id FROM imports WHERE created_by=? AND page_url=?
                        AND json_extract(CASE WHEN json_valid(payload_json) THEN payload_json END,'$.task_id')=?
                        AND json_extract(CASE WHEN json_valid(payload_json) THEN payload_json END,'$.sample_id')=?""",
                                           (ACTOR, target_url, task_id, sample_id)).fetchall()
                    if orphans:
                        record["unmatched_candidate_ids"] = [o[0] for o in orphans]
                        return _save(conn, key, record, "needs_reconciliation", "发现无回执绑定的历史候选，暂停重建以便对账")
                _save(conn, key, record, "reading", "已登记本次读取")
        if record["import_id"] is None:
            try:
                page = _read_one(product, target_url, transport, record)
            except _Rejected as exc:
                record["reason_code"] = exc.code
                with _write(conn):
                    return _stopped(conn, key, record) or _save(conn, key, record, "rejected", str(exc))
            except _ReadFailure as exc:
                record["reason_code"] = exc.code
                with _write(conn):
                    return _stopped(conn, key, record) or _save(conn, key, record, "failed", str(exc))
            with _write(conn):
                stopped = _stopped(conn, key, record)
                if stopped:
                    return stopped
                record["import_id"] = _raw_candidate(conn, product, page, record)
                raw = conn.execute("SELECT * FROM imports WHERE id=?", (record["import_id"],)).fetchone()
                record["candidate_before_parse_sha256"] = _snapshot(raw)
                record.update(stage="parse", reason_code="", parser_version=_parser_version())
                _save(conn, key, record, "parsing", "原文候选已保存，等待本地解析")
        with _write(conn):
            stopped = _stopped(conn, key, record) or _protected_candidate(conn, key, record)
            if stopped:
                return stopped
            record.update(stage="parse", reason_code="", parser_version=_parser_version())
            if record["status"] != "parsing":
                _save(conn, key, record, "parsing", "重试沿用已保存的原文候选")
            imp, model, enabled = core.parse_prepare(conn, record["import_id"], d09_task_id=task_id)
        try:
            result, by, note, error = core.parse_run(imp, model, enabled, use_llm=False)
        except Exception as exc:
            record["reason_code"] = "parse_error"
            with _write(conn):
                return (_stopped(conn, key, record) or _protected_candidate(conn, key, record)
                        or _save(conn, key, record, "failed", "本地解析失败，可重试：" + type(exc).__name__))
        with _write(conn):
            stopped = _stopped(conn, key, record) or _protected_candidate(conn, key, record)
            if stopped:
                return stopped
            if error or by != "本地规则" or not _valid_result(result, record):
                record["reason_code"] = "parse_error" if error else "parse_incomplete"
                return _save(conn, key, record, "failed", "本地规则报告错误" if error else "解析结果缺少同款标题、完整字段或对应的来源依据")
            result["code"] = product["public_style"]
            conn.execute("SAVEPOINT d09_candidate_result")
            core.parse_save(_CollectTransaction(conn), record["import_id"], result, by, note, error, d09_task_id=task_id)
            written = conn.execute("""SELECT kind,status,created_by,target_id,parsed_by,result_json FROM imports
                WHERE id=?""", (record["import_id"],)).fetchone()
            try:
                stored_result = json.loads(written["result_json"]) if written else None
            except (ValueError, TypeError):
                stored_result = None
            if (not written or tuple(written)[:5] != ("产品", "待核", ACTOR, None, by)
                    or not _valid_result(stored_result, record) or stored_result.get("code") != product["public_style"]
                    or any(stored_result[k] != result[k] for k in llm._PRODUCT_LABELS)):
                conn.execute("ROLLBACK TO d09_candidate_result")
                conn.execute("RELEASE d09_candidate_result")
                record.update(stage="save", reason_code="unconfirmed_save")
                return _save(conn, key, record, "needs_reconciliation", "未能核实本款解析结果写入，已保留原文候选待对账")
            conn.execute("RELEASE d09_candidate_result")
            return _save(conn, key, record, "success", "已读取并生成待核产品候选")


def collect_batch(conn, task_id, transport):
    return [collect_one(conn, task_id, sample, product["public_page"], transport)
            for sample, product in registered_products().items()]
