"""Read the registered site's product overview without following any link."""
import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlsplit

_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_INLINE = {"span", "em", "strong", "b", "i", "small", "sup", "sub"}
_SPEC_LABELS = {
    "material": "Composition", "size_range": "Size options", "measurements": "Garment measurements",
    "minimum_order": "Standard minimum order", "customization_minimum_order": "Customization minimum order",
    "reference_price": "Indicative unit price", "sample_timing": "Sample timing",
    "production_timing": "Production timing",
}
_STYLE = re.compile(r"\bJW-[A-Z]{2,5}-\d{3,}\b", re.I)
_GATE_HEADING = re.compile(
    r"(?:sign[ -]?in|log[ -]?in)(?: required| to continue)?|verify (?:that )?you are human|"
    r"human verification|security (?:check|verification)|captcha|access denied|登录|请先登录|安全验证|人机验证|验证码", re.I)
_PAGE_CONTROL_LABEL = re.compile(
    r"""(?:^|(?<=[;；。.!?！？|,，{:\n：]))\s*["']?(?:"""
    r"(?P<actor>actor|created[ _-]by|operator(?:[ _-]identity)?|操作身份|操作人|创建人)|"
    r"(?P<kind>kind|(?:candidate|record|task)[ _-](?:type|kind)|候选类型|记录类型|任务类型)|"
    r"(?P<status>status|(?:approval|review|audit)[ _-](?:status|state)|审核状态|审批状态|候选状态)|"
    r"(?P<permission>permissions?|role|操作权限|权限|角色)"
    r""")["']?\s*[:：=]""", re.I)


class AccessPage(ValueError):
    pass


class IncompletePage(ValueError):
    pass


class _Overview(HTMLParser):
    def __init__(self, product):
        super().__init__(convert_charrefs=True)
        self.product = product
        self.stack = []
        self.titles = []
        self.prose = []
        self.metadata_text = []
        self.rows = {}
        self.style_hints = []
        self.codes = []
        self.gate_headings = []
        self.gate_input = False
        self.incomplete = False
        self.overviews = self.copies = self.spec_blocks = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = set((a.get("class") or "").split())
        parent, text = self.stack[-1][1:] if self.stack else ("", None)
        role, capture = "", None
        hidden = ("hidden" in a or (a.get("aria-hidden") or "").lower() == "true" or
                  bool(re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", a.get("style") or "", re.I)))
        if tag == "input" and ((a.get("type") or "").lower() == "password" or
                               (a.get("name") or "").lower() in {"captcha", "g-recaptcha-response", "h-captcha-response"}):
            self.gate_input = True
        if parent == "skip" or hidden or tag in {"script", "style", "template", "noscript", "nav", "footer", "form", "aside"}:
            role = "skip"
        elif tag == "main":
            role = "main"
        elif tag == "section" and parent == "main" and "product-overview" in classes:
            role = "overview"
            self.overviews += 1
        elif tag == "div" and parent == "overview" and "product-copy" in classes:
            role = "copy"
            self.copies += 1
        elif tag == "h1" and parent == "copy" and a.get("id") == "product-title":
            capture = []
            self.titles.append(capture)
        elif tag in {"h1", "title"}:
            capture = []
            self.gate_headings.append(capture)
        elif parent == "copy" and tag == "p" and classes & {"product-intro", "product-image-note"}:
            capture = []
            self.prose.append(("Page text", capture))
        elif tag == "p" and parent == "copy":
            capture = []
            self.metadata_text.append(capture)
        elif tag == "ul" and parent == "copy" and "product-highlights" in classes:
            role = "highlights"
        elif tag == "li" and parent == "highlights":
            capture = []
            self.prose.append(("Page highlight", capture))
        elif tag == "div" and parent == "copy" and "product-actions" in classes:
            role = "actions"
        elif tag == "a" and parent == "actions":
            target = urlsplit(urljoin(self.product["public_page"], a.get("href") or ""))
            hints = parse_qs(target.query, keep_blank_values=True).get("style", [])
            if hints:
                page = urlsplit(self.product["public_page"])
                if (target.scheme, target.netloc, target.path) != (page.scheme, page.netloc, "/member/index.html"):
                    raise ValueError("款式身份参数不属于该页面模板的商品入口")
                self.style_hints.extend(hints)
        elif tag == "div" and parent == "copy" and a.get("id") == "specifications" and "product-specifications" in classes:
            role = "specs"
            self.spec_blocks += 1
        elif tag == "p" and parent == "specs":
            capture = []
            self.prose.append(("Page specification note", capture))
        elif tag == "dl" and parent == "specs":
            role = "list"
        elif tag == "div" and parent == "list" and a.get("data-spec") in _SPEC_LABELS:
            key = a["data-spec"]
            if key in self.rows:
                raise ValueError("商品区含重复规格行")
            role = "row:" + key
            self.rows[key] = {}
        elif tag == "div" and parent == "list" and a.get("data-spec"):
            self.metadata_text.append([a["data-spec"] + ":"])
        elif tag in {"dt", "dd"} and parent.startswith("row:"):
            row = self.rows[parent[4:]]
            if tag in row:
                raise ValueError("同一规格行含重复标签或值")
            capture = row[tag] = []
            if tag == "dd":
                row["pending"] = "spec-pending" in classes
        elif tag in _INLINE and text is not None:
            capture = text
        elif tag == "br" and text is not None:
            text.append("\n")

        if role in {"copy", "overview"}:
            for attr, key in (("data-style-code", "public_style"), ("data-source-id", "source_id"), ("data-product-slug", "slug")):
                if attr in a and a[attr] != str(self.product[key]):
                    raise ValueError("商品区明示身份与登记不符")
            if a.get("data-style-code"):
                self.codes.append(a["data-style-code"])
        if tag == "link" and self.stack and self.stack[-1][0] == "head" and "canonical" in (a.get("rel") or "").lower().split():
            if urljoin(self.product["public_page"], a.get("href") or "") != self.product["public_page"]:
                raise ValueError("页面 canonical 与本款登记地址不符")
        if tag not in _VOID:
            self.stack.append((tag, role, capture))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                if any(role in {"main", "overview", "copy", "specs", "list"} or role.startswith("row:")
                       for _, role, _ in self.stack[i + 1:]):
                    self.incomplete = True
                del self.stack[i:]
                return

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_data(self, data):
        if self.stack and self.stack[-1][2] is not None:
            self.stack[-1][2].append(data)


def _plain(parts):
    return " ".join("".join(parts).split())


def extract_product(html, product):
    """Return the verified title, normalized product text and displayed spec cells."""
    parser = _Overview(product)
    parser.feed(html.decode("utf-8-sig", errors="strict") if isinstance(html, bytes) else html)
    parser.close()
    headings = [_plain(parts).rstrip(".!。！") for parts in parser.gate_headings + parser.titles]
    if any(_GATE_HEADING.fullmatch(heading) for heading in headings) or (not parser.titles and parser.gate_input):
        raise AccessPage("页面要求登录或验证，未取得商品正文")
    if parser.incomplete or any(tag in {"html", "body", "main"} or role in {"overview", "copy", "specs", "list"}
                                or role.startswith("row:") for tag, role, _ in parser.stack):
        raise IncompletePage("文档或商品结构没有完整结束，请重新读取")
    if (parser.overviews, parser.copies, parser.spec_blocks, len(parser.titles)) != (1, 1, 1, 1):
        raise ValueError("无法唯一定位本款商品正文、规格区及标题")
    title = _plain(parser.titles[0])
    if not title or title != product["title"]:
        raise ValueError("产品标题与登记的同款 H1 不符")
    prose = [(label, _plain(value)) for label, value in parser.prose]
    rows = []
    for key, row in parser.rows.items():
        if "dt" not in row or "dd" not in row:
            raise ValueError("商品规格缺少可定位的标签或值")
        label, value = _plain(row["dt"]), _plain(row["dd"])
        if label.casefold() != _SPEC_LABELS[key].casefold():
            raise ValueError("商品规格标签与页面字段标记不符")
        rows.append(dict(key=key, label=label, value=value, pending=row["pending"] or value.casefold() == "to confirm"))
    if not rows or not any(r["value"] and not r["pending"] for r in rows):
        raise ValueError("商品区无可读取的规格原值")
    visible = [title, *(v for _, v in prose), *(r["value"] for r in rows)]
    codes = {*parser.codes, *(m.upper() for t in visible for m in _STYLE.findall(t))}
    if codes - {product["public_style"]} or set(parser.style_hints) - {product["slug"]}:
        raise ValueError("商品内容含与登记不符的款号或款式参数")
    if not codes and not parser.style_hints:
        raise ValueError("商品区缺少可独立核对的身份依据")
    anchor = "页面款号=" + product["public_style"] if codes else "商品入口 style=" + product["slug"]
    basis = "正文 H1=" + title + "；" + anchor + "；来源登记 ID 来自 D09"
    lines = ["Product title: " + title, *(label + ": " + text for label, text in prose if text)]
    for row in rows:
        if row["pending"]:
            lines.append("Page pending (" + row["label"] + "): " + row["value"])
        lines.append("specs." + row["key"] + ": " + ("" if row["pending"] else row["value"]))
    # Only names go into the receipt. Candidate identity and status come from the collection task.
    audit_parts = [*parser.titles, *(parts for _, parts in parser.prose),
                   *(row["dd"] for row in parser.rows.values()), *parser.metadata_text]
    ignored = {match.lastgroup for parts in audit_parts for match in _PAGE_CONTROL_LABEL.finditer("".join(parts))}
    return dict(title=title, body="\n".join(lines), identity_basis=basis, specs=rows,
                ignored_page_fields=sorted(ignored))
