"""Immutable field evidence for a registered product's offline candidate imports."""
import hashlib
import json
import re
from contextlib import contextmanager

from llm import _HISTORICAL

BASE_FIELDS = ("composition", "construction", "gauge", "sizes", "moq", "moq_custom")
_FIELD_LABELS = {
    "specs.material": "composition", "material": "composition", "composition": "composition",
    "sheet.constructions": "construction", "construction": "construction",
    "sheet.gauge": "gauge", "gauge": "gauge", "decoration": "decoration",
    "specs.size_range": "sizes", "sizes": "sizes", "size range": "sizes",
    "specs.minimum_order": "moq", "moq": "moq",
    "specs.customization_minimum_order": "moq_custom", "customization minimum order": "moq_custom",
}
_ID_COLUMNS = "id, import_id, style, source_id, slug, channel, source_ref, revision"
_SIZES = re.compile(r"(?:\d+\s*(?:months?|years?|[my])|X{0,4}[SL]|[ML])", re.I)
_GAUGE = re.compile(r"\d+(?:\.\d+)?\s*gg", re.I)


def resolve_identity(registry, style, source_id, slug):
    """Require the exact registered tuple; no lookup by title, fibre or needle gauge."""
    matches = [p for p in registry.values() if p["public_style"] == style
               or str(p["source_id"]) == str(source_id) or p["slug"] == slug]
    if len(matches) != 1 or (style, str(source_id), slug) != (
            matches[0]["public_style"], str(matches[0]["source_id"]), matches[0]["slug"]):
        raise ValueError("未登记或不一致的款号、来源 ID 与页面标识")
    return matches[0]


def _field_value(label, raw):
    if raw in ("[blank]", "[]"):
        return ""
    if label == "sheet.constructions" and raw.startswith("["):
        items = json.loads(raw)
        if not isinstance(items, list) or any(not isinstance(item, str) for item in items):
            raise ValueError("组织摘录应为文字列表")
        return ", ".join(items)
    return raw


def _add(fields, key, label, raw, value, start, end, source_locator):
    if key in fields:
        raise ValueError("同份摘录含重复字段，请核对来源：" + label)
    at = f"L{start}" if start == end else f"L{start}–L{end}"
    fields[key] = dict(label=label, raw=raw, value=value, line_start=start, line_end=end,
                       locator=f"{source_locator} · {at}")


def _labelled_fields(lines, first_line, source_locator):
    fields = {}
    for index, line in enumerate(lines, first_line):
        if _HISTORICAL.fullmatch(line.strip()):
            break
        for part in line.split(" | "):
            label, sep, raw = part.partition(":")
            label, raw = label.strip(), raw.strip()
            key = _FIELD_LABELS.get(label.casefold())
            if sep and key:
                _add(fields, key, label, raw, _field_value(label.casefold(), raw),
                     index, index, source_locator)
    return fields


def _archived_fields(lines, first_line, source_locator, hint):
    """For label-poor excerpts, use only fields actually identified by their source locator."""
    fields, sizes, unmatched = {}, [], []
    hint = hint.casefold()
    for index, raw in enumerate(lines, first_line):
        if not raw.strip():
            continue
        if "gauge" in hint and _GAUGE.fullmatch(raw):
            _add(fields, "gauge", "Gauge", raw, raw, index, index, source_locator)
        elif ("成分" in hint or "composition" in hint or "material" in hint) and "%" in raw:
            _add(fields, "composition", "composition", raw, raw, index, index, source_locator)
        elif "size" in hint and _SIZES.fullmatch(raw):
            sizes.append((index, raw))
        elif "customization" in hint and re.search(r"\bmin(?:imum)?\.?\s+order\b", raw, re.I):
            _add(fields, "moq_custom", "Customization options", raw, raw, index, index, source_locator)
        else:
            unmatched.append((index, raw))
    if sizes:
        indices, values = zip(*sizes)
        if indices[-1] - indices[0] + 1 != len(indices):
            raise ValueError("历史尺码摘录不连续，需要逐段标注")
        _add(fields, "sizes", "Size", "\n".join(values), ", ".join(values),
             indices[0], indices[-1], source_locator)
    # An explicitly identified decoration with one remaining plain-text item has an unambiguous location.
    if "decoration" in hint and len(unmatched) == 1:
        index, raw = unmatched[0]
        if re.fullmatch(r"[^\d:：%|]+", raw):
            _add(fields, "decoration", "Decoration", raw, raw, index, index, source_locator)
    return fields


def _extract(row, registry):
    lines = row["raw_text"].splitlines()
    identity = {}
    for line in lines:
        key, sep, value = line.partition(":")
        if key not in ("Sample", "Style", "Source ID", "Slug"):
            break
        if not sep or not value.strip() or key in identity:
            raise ValueError("产品身份头不完整")
        identity[key] = value.strip()
    offset = len(identity)
    if not all(key in identity for key in ("Style", "Source ID", "Slug")) or len(lines) < offset + 3:
        raise ValueError("缺少款号、来源 ID、页面标识或版本正文")
    style, source_id, slug = (identity[k] for k in ("Style", "Source ID", "Slug"))
    product = resolve_identity(registry, style, source_id, slug)
    sample = identity.get("Sample")
    if sample and (sample in registry or re.fullmatch(r"PC\d+", sample, re.I)) and registry.get(sample) != product:
        raise ValueError("批内样本标识与已登记款号、来源 ID 不符")
    source, version_line = lines[offset:offset + 2]
    body, first_line = lines[offset + 2:], offset + 3
    if row["source"] == "阿里国际站" and not row["page_url"] and source == product["history_file"]:
        date = re.match(r"(\d{4}-\d{2}-\d{2})(?:\b|，)", version_line)
        if not date:
            raise ValueError("缺少历史摘录版次或日期")
        channel, revision = "archive", date[1]
        fields = _archived_fields(body, first_line, source + " · " + version_line, version_line)
    elif row["source"] == "独立站" and source == row["page_url"] == product["public_page"]:
        tag, sep, revision = version_line.partition(": ")
        channel = {"Source revision": "site", "Synthetic version": "simulation"}.get(tag)
        if not channel or not sep or not revision.strip():
            raise ValueError("缺少归档或模拟版本标记")
        fields = _labelled_fields(body, first_line, source + " · " + revision)
    else:
        raise ValueError("候选渠道或来源与本款登记不一致")
    if not fields:
        raise ValueError("没有可定位的版本字段")
    return (style, source_id, slug, channel, source, revision,
            hashlib.sha256(row["raw_text"].encode("utf-8")).hexdigest(),
            json.dumps(fields, ensure_ascii=False))


def _schema(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS candidate_versions (
        id INTEGER PRIMARY KEY, import_id INTEGER NOT NULL UNIQUE REFERENCES imports(id),
        style TEXT NOT NULL, source_id TEXT NOT NULL, slug TEXT NOT NULL,
        channel TEXT NOT NULL, source_ref TEXT NOT NULL, revision TEXT NOT NULL,
        body_sha256 TEXT NOT NULL, fields_json TEXT NOT NULL,
        UNIQUE(channel, source_ref, revision))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS candidate_version_inputs (
        import_id INTEGER PRIMARY KEY REFERENCES imports(id),
        version_id INTEGER NOT NULL REFERENCES candidate_versions(id))""")


def _has_table(conn, name):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def _snapshot(row):
    result = dict(row)
    result["fields"] = json.loads(result.pop("fields_json"))
    return result


@contextmanager
def candidate_transaction(conn):
    """A nested savepoint keeps the caller's earlier work pending on success or rejection."""
    conn.execute("SAVEPOINT candidate_write")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK TO candidate_write")
        raise
    finally:
        conn.execute("RELEASE candidate_write")


def register_version(conn, import_id, registry):
    """Only the trusted offline caller supplies the registry. Repeated identical captures share a version."""
    with candidate_transaction(conn):
        row = conn.execute("SELECT * FROM imports WHERE id=? AND kind='产品' AND status='待核'",
                           (import_id,)).fetchone()
        if row is None:
            raise ValueError("需使用现存的待核产品候选")
        payload = _extract(row, registry)
        style, source_id, slug, channel, source, revision, digest, _ = payload
        _schema(conn)
        conflicts = conn.execute(
            """SELECT 1 FROM candidate_versions WHERE (style=? OR source_id=? OR slug=?)
               AND NOT (style=? AND source_id=? AND slug=?) LIMIT 1""",
            (style, source_id, slug, style, source_id, slug)).fetchone()
        if conflicts:
            raise ValueError("登记身份与该库已有款式冲突")
        conn.execute("""INSERT INTO candidate_versions
                     (import_id,style,source_id,slug,channel,source_ref,revision,body_sha256,fields_json)
                     VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(channel,source_ref,revision) DO NOTHING""",
                     (import_id, *payload))
        saved = conn.execute("""SELECT * FROM candidate_versions
                              WHERE channel=? AND source_ref=? AND revision=?""",
                             (channel, source, revision)).fetchone()
        if saved["body_sha256"] != digest or (saved["style"], saved["source_id"], saved["slug"]) != payload[:3]:
            raise ValueError("同来源同版次出现不同内容或身份，请核对新版本")
        conn.execute("""INSERT INTO candidate_version_inputs(import_id,version_id) VALUES(?,?)
                     ON CONFLICT(import_id) DO NOTHING""", (import_id, saved["id"]))
        linked = conn.execute("SELECT version_id FROM candidate_version_inputs WHERE import_id=?",
                              (import_id,)).fetchone()[0]
        if linked != saved["id"]:
            raise ValueError("同一候选已经关联另一版本")
        return _snapshot(saved)


def get_version(conn, version_id):
    if _has_table(conn, "candidate_versions"):
        row = conn.execute("SELECT * FROM candidate_versions WHERE id=?", (version_id,)).fetchone()
        if row:
            return _snapshot(row)
    raise ValueError("找不到候选版本")


def version_for_import(conn, import_id):
    if not _has_table(conn, "candidate_version_inputs"):
        return None
    row = conn.execute("""SELECT v.* FROM candidate_version_inputs i
                       JOIN candidate_versions v ON v.id=i.version_id WHERE i.import_id=?""",
                       (import_id,)).fetchone()
    return _snapshot(row) if row else None


def list_product_versions(conn, version_id):
    if not _has_table(conn, "candidate_versions"):
        return []
    version = get_version(conn, version_id)
    return [dict(row) for row in conn.execute(
        f"SELECT {_ID_COLUMNS} FROM candidate_versions WHERE style=? AND source_id=? AND slug=? ORDER BY id",
        (version["style"], version["source_id"], version["slug"]))]


def field_diff_status(left, right):
    """Compare two observed field records, preserving explicit blanks versus missing evidence."""
    if left is None:
        return "both_unobserved" if right is None else "left_unobserved"
    if right is None:
        return "right_unobserved"
    a, b = left["value"], right["value"]
    if a == b:
        return "same" if a else "both_empty"
    if not a:
        return "left_empty"
    return "right_empty" if not b else "changed"


def compare_versions(conn, left_id, right_id):
    left, right = get_version(conn, left_id), get_version(conn, right_id)
    if left["id"] == right["id"]:
        raise ValueError("请选择同款的两个不同版本")
    if any(left[k] != right[k] for k in ("style", "source_id", "slug")):
        raise ValueError("不同款不能关联版本或比较为同款修订")
    relation = ("same_source_versions" if (left["channel"], left["source_ref"]) ==
                (right["channel"], right["source_ref"]) else "cross_source")
    fields = {}
    for key in dict.fromkeys((*BASE_FIELDS, *left["fields"], *right["fields"])):
        a, b = left["fields"].get(key), right["fields"].get(key)
        fields[key] = {"status": field_diff_status(a, b), "left": a, "right": b}
    return {"relation": relation, "left_id": left_id, "right_id": right_id, "fields": fields,
            "change_count": sum(f["status"] in {"changed", "left_empty", "right_empty"} for f in fields.values()),
            "unobserved_count": sum(f["status"].endswith("unobserved") for f in fields.values())}
