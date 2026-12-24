"""Compare a product candidate's observed source fields without applying historical values."""
from collections import defaultdict
from decimal import Decimal
import re

from candidate_versions import field_diff_status
from llm import _HISTORICAL

# Semantic field, candidate field to compare, relation, reviewer-facing reason.
_HISTORY_LABELS = {
    "material": ("material", "material", "same_field", "核对各纤维比例，实际批次按纱线单确认。"),
    "composition": ("material", "material", "same_field", "核对各纤维比例，实际批次按纱线单确认。"),
    "gauge": ("gauge", "gauge", "same_field", "对照历史与当前针距，当前未写时不补旧值。"),
    "size": ("sizes", "sizes", "same_field", "保留各自原码及枚举范围，不换算年龄码、数字码或尺寸。"),
    "size(us)": ("sizes", "sizes", "same_field", "括号数字属于尺码标签，成衣测量需独立数据。"),
    "age": ("sizes", "sizes", "different_scope", "年龄属性与实际可选尺码适用范围须分别核实。"),
    "moq": ("moq", "moq", "same_field", "普通门槛逐项保留数值和单位，件、套不能直接折算。"),
    "set type": ("set_components", None, "source_only", "保留来源的套装件数或形式；部件明细仍需单独清单核实。"),
    "purchase tier": ("moq", "moq", "different_scope", "购买区的数量档和当前普通起订量分别列示，保留原单位。"),
    "customization option": ("moq_custom", "moq_custom", "same_field", "原标签、最低数量和单位保留；实际可提供的定制服务及适用范围待核。"),
    "decoration": ("construction", "construction", "different_scope", "装饰工艺与针织组织分列，不能合成已确认的同一工艺。"),
    "weaving method": ("construction", "construction", "different_scope", "来源所记针织方法与当前组织分列，方法不能补组织空值。"),
    "construction": ("construction", "construction", "same_field", "核对两处明示的针织组织。"),
    "garment measurements": ("measurements", "measurements", "same_field", "只核对已明确归属于成衣的测量及单位。"),
    "garment net weight": ("net_weight", "net_weight", "same_field", "只对照成衣净重，保留原单位。"),
    "size chart": ("size_chart", "size_chart", "same_field", "两处明示的尺码表分别保留。"),
    "sample option": ("sample_terms", "sample_terms", "different_scope", "平台是否支持限期样品单，与内容所列付款后样品估时分开核查。"),
    "product type": ("name", "name", "different_scope", "历史类别标签与本款当前名称分列，款型须按对应版次核实。"),
    "product title": ("name", "name", "different_scope", "历史款名与当前标题分列，原文措辞各自保留。"),
    "pattern type": ("pattern", "name", "different_scope", "历史花型属性单列，与当前产品描述核对。"),
    "closure type": ("closure", "name", "different_scope", "历史门襟属性单列，未据此确认当前款型或结构。"),
    "single package size": ("measurements", "measurements", "different_scope", "包装尺寸不能补成衣测量或尺码表。"),
    "single gross weight": ("net_weight", "net_weight", "different_scope", "包装毛重不能补成衣净重。"),
}
_MARKER = re.compile(r"attributes|purchase|L\d+(?:\s*[–-]\s*\d+)?", re.I)
_SIZE_TOKEN = re.compile(r"(?:\d+(?:\s*(?:months?|years?|[my]))?|X{0,4}[SL]|M)(?:\(\d+\))?", re.I)
_TYPE_TOKEN = re.compile(r"\b(?:sweaters?|cardigans?|dresses|dress|pullovers?|jumpsuits?|knitwear|knit sets?)\b", re.I)
_MINIMUM = re.compile(r"min(?:imum)?\.?\s+order\s*:\s*\d[\d,]*\s*(?:pieces?|pcs?|sets?)\b", re.I)
_MIN_ORDER_PREFIX = r"min(?:imum)?\.?\s+order\s*:\s*"
_CUSTOM_THRESHOLD = re.compile(
    r"(?P<service>[a-z]+(?:[ -][a-z]+)*?)\s*"
    rf"(?:(?P<paren>\()\s*{_MIN_ORDER_PREFIX}|·\s*{_MIN_ORDER_PREFIX}|:\s*(?:{_MIN_ORDER_PREFIX})?)"
    r"(?P<number>[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d*)\s+(?P<unit>pieces?|pcs?|sets?|units?)\s*(?(paren)\))"
)
_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def _plain(line):
    return re.sub(r"^\s*-\s*(?:generic|paragraph):\s*", "", line).strip()


def _blocks(lines, source_id):
    """Emit blocks bounded by their source's own attributes/purchase/original-line markers."""
    multiple_sources = sum(bool(_HISTORICAL.fullmatch(line.strip())) for line in lines) > 1
    source, revision, marker, start = "", "", "", 0
    for index in range(len(lines) + 1):
        line = lines[index].strip() if index < len(lines) else ""
        header = _HISTORICAL.fullmatch(line)
        if index < len(lines) and not header and not (source and _MARKER.fullmatch(line)):
            continue
        if source and marker and start < index:
            yield source, revision, marker, start + 1, index, lines[start:index]
        if header:
            header_parts = re.split(r"[:：]", line, maxsplit=1)
            source = header_parts[1].strip() if len(header_parts) > 1 else ""
            path_id = re.search(r"/(?:raw|sources)/(\d+)/", source.replace("\\", "/"))
            if ((path_id and source_id and path_id[1] != source_id)
                    or (multiple_sources and not (path_id and source_id and path_id[1] == source_id))):
                source = ""
            revision = lines[index + 1].strip() if index + 1 < len(lines) else ""
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", revision):
                revision = ""
            marker = ""
        else:
            marker, start = line, index + 1


def _identify(values, marker):
    head = values[0]
    key = head.casefold()
    if key in _HISTORY_LABELS and len(values) > 1:
        return key, head, ", ".join(values[1:])
    parts = re.split(r"[:：]", head, maxsplit=1)
    if len(parts) == 2 and parts[0].casefold() in _HISTORY_LABELS and parts[1].strip():
        return parts[0].casefold(), parts[0], ", ".join([parts[1].strip(), *values[1:]])
    if re.fullmatch(r"\d+\s*days?\s+sample\s+order\s+lead\s+time", head, re.I) and len(values) > 1:
        return "sample option", head, ", ".join(values[1:])
    if marker.casefold() == "purchase" and re.match(r"^[\w -]+\s*\(", head) and _MINIMUM.search(head):
        return "customization option", "购买定制选项", head
    if re.fullmatch(r"\d[\d,]*\s*[–-]\s*\d[\d,]*\s+(?:pieces?|pcs?|sets?)", head, re.I):
        return "purchase tier", "购买数量档", head
    if all(_SIZE_TOKEN.fullmatch(value) for value in values):
        return "size", "尺码标签", ", ".join(values)
    if re.fullmatch(r"\d+(?:\.\d+)?\s*gg", head, re.I):
        return "gauge", "针距", head
    if re.match(r"\d+(?:\.\d+)?\s*%\s*[A-Za-z]", head):
        return "composition", "成分", head
    if re.fullmatch(r"embroidery|embellishment|appliqu[eé]", head, re.I):
        return "decoration", "历史装饰用语", head
    if _TYPE_TOKEN.search(head):
        kind = "product type" if head.isupper() else "product title"
        return kind, "历史类别词" if head.isupper() else "历史款名", head
    return None


def _historical_records(lines, source_id):
    records = []
    option = None
    for source, revision, marker, start, end, block in _blocks(lines, source_id):
        values = [_plain(line) for line in block if line.strip() and not re.match(r'^\s*-\s*generic\s+"', line)]
        if not values:
            option = None
            continue
        raw = "\n".join(block)
        if marker.casefold() == "purchase" and len(values) == 1 and re.fullmatch(r"Season|Gauge|Material|Logo|Packaging|Graphic", values[0], re.I):
            option = (source, revision, start, end, values[0])
            continue
        if option and (source, revision, marker.casefold(), start) == (option[0], option[1], "purchase", option[3] + 2) and _MINIMUM.fullmatch(values[0]):
            start, name = option[2], option[4]
            raw = "\n".join(lines[start-1:end])
            ident = ("customization option", name, name + " · " + values[0])
        else:
            ident = _identify(values, marker)
        option = None
        if ident:
            key, label, value = ident
            records.append((key, dict(label=label, value=value, raw=raw, source=source,
                                      revision=revision, section=marker, line_start=start, line_end=end,
                                      locator=f"{source} · {revision} · {marker} · L{start}–L{end}")))
    return records


def _normalized(field, fact):
    # Only suppress orthographic differences. Never convert garment sizes, assume per-option scope, or convert pieces to sets.
    value = fact["value"].casefold().strip()
    if not value:
        return ""
    if field == "material":
        value = re.sub(r"\s+", "", value)
        # Drop separators between complete fibre entries, never punctuation inside a number.
        return re.sub(r"(?<=[^\W\d_])[,;/，](?=\d)", "", value)
    if field == "gauge":
        return re.sub(r"\s+", "", value)
    if field == "moq_custom":
        # An unparsed qualifier or tier keeps the original wording for manual review.
        thresholds = []
        for entry in re.split(r"\s*[;\n]\s*", value):
            match = _CUSTOM_THRESHOLD.fullmatch(entry)
            if not match:
                return value
            thresholds.append((match["service"], match["number"].replace(",", ""), match["unit"]))
        return tuple(thresholds)
    if field == "sizes":
        prefix = re.match(r"^(us|uk|eu)\b(?:\s+(?:size|label)s?)?\s*[:：]?\s*", value)
        region = re.search(r"\b(us|uk|eu)\b", fact["label"], re.I)
        system = prefix[1] if prefix else region[1].casefold() if region else ""
        if prefix:
            value = value[prefix.end():]
        return system + "|" + re.sub(r"\s*[,，]\s*", ",", value)
    return value


def _comparison(field, relation, left, right, reason):
    raw_status = field_diff_status(left, right)
    status = raw_status
    if relation == "same_field" and left and right:
        status = field_diff_status({"value": _normalized(field, left)},
                                   {"value": _normalized(field, right)})
    return dict(field=field, relation=relation, status=status, raw_status=raw_status,
                left=left, right=right, reason=reason)


def product_source_differences(text, result):
    """Compare attributable excerpts and conditions. This is candidate evidence only."""
    lines = text.splitlines()
    split = next((i for i, line in enumerate(lines) if _HISTORICAL.fullmatch(line.strip())), len(lines))
    header = lines[:split]
    source_id = next((s.partition(":")[2].strip() for s in header if s.startswith("Source ID:")), "")
    url = next((s.strip() for s in header if s.strip().startswith(("http://", "https://"))), "")
    current = {}
    for key, ev in result.get("field_evidence", {}).items():
        start, end = ev.get("line_start"), ev.get("line_end")
        if isinstance(start, int) and isinstance(end, int) and 1 <= start <= end <= split:
            current[key] = {**ev, "source": ev.get("source_ref") or ev.get("source") or url, "section": "current"}
    rows, groups = [], defaultdict(list)
    for key, old in _historical_records(lines, source_id):
        field, target, relation, reason = _HISTORY_LABELS[key]
        new = current.get(target)
        if field == "material" and new:
            percents = [Decimal(x) for x in _PERCENT.findall(new["value"])]
            if len(percents) > 1:
                reason += f" 当前列出 {len(percents)} 种比例，合计 {sum(percents):f}%。"
        rows.append(_comparison(field, relation, old, new, reason))
        groups[field].append(old)
    # Compare selectors with product attributes on that same archived source. Overlapping age ranges
    # and individual purchasable sizes are not interchangeable with a current supplier commitment.
    for field in ("sizes", "name", "pattern", "closure", "moq"):
        alternatives = groups["name"] if field in ("pattern", "closure") else groups[field]
        for purchasing in (o for o in alternatives if o["section"].casefold() == "purchase"):
            for attr in (o for o in groups[field] if o["section"].casefold() == "attributes"
                         and o["source"] == purchasing["source"] and o["revision"] == purchasing["revision"]):
                reason = "属性与购买区的原文分别列示，适用范围须按该款核对。"
                if field == "sizes":
                    reason += " 不将属性上限视为可选尺码，也不换算年龄码与数字码。"
                rows.append(_comparison(field, "different_scope", attr, purchasing, reason))
    if current.get("moq", {}).get("value") and current.get("moq_custom", {}).get("value"):
        rows.append(_comparison("moq_custom", "different_scope", current["moq"], current["moq_custom"],
                                "普通采购和定制分别适用自己的起订量；即使数字相同，也要保留选项和单位。"))
    return rows

