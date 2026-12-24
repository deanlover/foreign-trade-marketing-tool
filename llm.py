# -*- coding: utf-8 -*-
"""本机大模型（Ollama）对接（v1.2）。只用 Python 标准库。

原则：
- 默认本机 Ollama；显式选择普通网络 API 且许可外发后，仅发送通过逐字段核验的公开产品规格。
- 名字带 cloud 的模型在 Ollama 云端运行，一律拒绝。
- 模型结果只是“AI 建议·待核”，由业务员核对确认后才入库；模型不能把事实改成“已核实”。
- Ollama 没开或出错时退回本地规则（只提取邮箱、网址等明确写出的内容），不影响工具使用。
"""
import html
import json
import os
import re
from urllib.error import URLError
from urllib.parse import urlparse, unquote
from urllib.request import Request, urlopen, build_opener, HTTPRedirectHandler, ProxyHandler

DEFAULT_HOST = "http://127.0.0.1:11434"
DEFAULT_MODEL = "qwen3:14b"
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
MAX_CHARS = 12000  # 送给模型的原文上限，超出部分截掉并提示
TIMEOUT = 180
MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class LLMError(Exception):
    """模型不可用或返回无法使用；调用方应退回本地规则。"""


def host():
    h = (os.environ.get("OLLAMA_HOST") or DEFAULT_HOST).strip()
    if not re.match(r"^https?://", h):
        h = "http://" + h
    # Ollama 的通配监听地址应通过本机回环地址访问。
    h = re.sub(r"^(https?://)0\.0\.0\.0(?=[:/]|$)", r"\g<1>127.0.0.1", h)
    return h.rstrip("/")


def check_local(h=None):
    """只允许本机地址，防止客户资料被发到别的机器。"""
    name = (urlparse(h or host()).hostname or "").lower()
    if name not in LOCAL_HOSTS:
        raise LLMError("只允许连接本机的 Ollama（127.0.0.1），当前设置是 %s" % name)


def is_cloud(model):
    m = (model or "").lower()
    return "cloud" in m.split(":")[-1] or m.endswith("-cloud")


def _call(path, payload=None, timeout=10):
    endpoint = host()
    check_local(endpoint)
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = Request(endpoint + path, data=data, headers={"Content-Type": "application/json"},
                  method="POST" if data is not None else "GET")
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except (URLError, OSError, ValueError) as e:
        raise LLMError("连不上本机 Ollama（%s）：%s" % (host(), e))


def status():
    """Ollama 是否在线、有哪些本地模型（云端模型不列出）。"""
    try:
        tags = _call("/api/tags", timeout=3)
    except LLMError as e:
        return {"online": False, "models": [], "hidden_cloud": [], "error": str(e), "host": host()}
    models, cloud = [], []
    for m in tags.get("models", []):
        name = m.get("name") or m.get("model") or ""
        if is_cloud(name) or m.get("remote_host") or m.get("remote_model"):
            cloud.append(name)
        else:
            models.append({"name": name, "size_gb": round((m.get("size") or 0) / 1e9, 1)})
    return {"online": True, "models": models, "hidden_cloud": cloud, "host": host()}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):return None


def network_config(values):
    if not isinstance(values,dict) or set(values)-{'base_url','model','key_env','allowed'}:
        raise LLMError('只保存API地址、模型ID、密钥环境变量名称和外发许可，不接收密钥值')
    value={k:str(values.get(k,'')).strip() for k in ('base_url','model','key_env')}
    u=urlparse(value['base_url'])
    path=unquote(u.path).lower()
    if u.scheme!='https' or not u.hostname or u.username or u.password or u.query or u.fragment:
        raise LLMError('网络API需使用不含账号、查询参数的HTTPS基础地址')
    if re.search(r'/(plan|coding)(/|$)',path) or 'coding-plan' in path:
        raise LLMError('Agent / Coding 套餐端点不能用于业务，请配置普通API')
    if not value['model'] or len(value['model'])>180 or not re.fullmatch(r'(?:[A-Z][A-Z0-9_]*_)?API_KEY',value['key_env']):
        raise LLMError('请填写模型ID和密钥环境变量名称；不要填写真实密钥')
    value['base_url']=value['base_url'].rstrip('/')
    value['allowed']=values.get('allowed') is True
    return value


def network_status(values):
    if not values:return {'ready':False,'configured':False}
    config=network_config(values)
    return {**config,'configured':True,'ready':bool(os.environ.get(config['key_env']))}


def network_call(payload,config):
    config=network_config(config)
    if not config['allowed']:raise LLMError('尚未许可将本次资料发送到所选服务商')
    # 此入口也可能被直接调用。拒收现成的 messages 和任意附加上下文。
    if not isinstance(payload, dict) or set(payload) != {"kind", "text"}:
        raise LLMError("网络解析只接收公开产品规格")
    product = public_product_text(payload["kind"], payload["text"])
    if not product:
        raise LLMError("资料未通过公开产品校验，未发送")
    messages = [{"role": "system", "content": PROMPTS["产品"]}, {"role": "user", "content": product}]
    key=os.environ.get(config['key_env'])
    if not key:raise LLMError('主机尚未配置指定密钥环境变量')
    body={'model':config['model'],'messages':messages,'temperature':0,'stream':False,
          'response_format':{'type':'json_object'},'max_tokens':4096}
    req=Request(config['base_url']+'/chat/completions',data=json.dumps(body).encode('utf-8'),headers={'Content-Type':'application/json','Authorization':'Bearer '+key})
    try:
        with build_opener(NoRedirect()).open(req,timeout=TIMEOUT) as response:
            raw=response.read(MAX_RESPONSE_BYTES+1)
        if len(raw)>MAX_RESPONSE_BYTES:raise ValueError('response too large')
        data=json.loads(raw)
        choices=data.get('choices')
        if not isinstance(choices,list) or len(choices)!=1 or not isinstance(choices[0],dict) or choices[0].get('finish_reason')!='stop':raise ValueError('incomplete response')
        message=choices[0].get('message')
        if not isinstance(message,dict) or message.get('tool_calls') or message.get('function_call') or not isinstance(message.get('content'),str) or not message['content'].strip():raise ValueError('unsupported response')
        return {'message':{'content':message['content']}}
    except Exception:
        raise LLMError('网络模型请求失败，保留原资料；未切换到本地模型') from None


def verify_local_model(model):
    if is_cloud(model):raise LLMError('本地来源拒绝云端模型，请显式选择网络API')
    try:
        tags=_call('/api/tags',timeout=5)
        candidates=[m for m in tags['models'] if (m.get('name') or m.get('model'))==model]
        if len(candidates)!=1 or candidates[0].get('remote_host') or candidates[0].get('remote_model'):
            raise LLMError('所选模型不是已核实的本地模型')
        metadata=_call('/api/show',{'model':model},timeout=5)
        if not isinstance(metadata,dict) or metadata.get('remote_host') or metadata.get('remote_model'):
            raise LLMError('所选模型指向远程服务，请显式选择网络API')
    except (LLMError,KeyError,TypeError):
        raise LLMError('无法核实所选模型在本机运行，未发送资料；请检查本地模型或显式配置网络API') from None


def html_to_text(raw):
    """粘贴的网页或另存的 HTML 转成纯文本；纯文本原样整理空白。"""
    t = raw or ""
    if re.search(r"<(html|body|div|table|span|p|br|td)\b", t, re.I):
        t = re.sub(r"(?is)<(script|style|noscript|svg|head)\b.*?</\1>", " ", t)
        t = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d|td|th|section)>", "\n", t)
        t = re.sub(r"(?s)<[^>]+>", " ", t)
        t = html.unescape(t)
    t = t.replace("\r", "")
    t = re.sub(r"[ \t ]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n", t)
    return t.strip()


# ---------------------------------------------------------------- 三类导入的输出格式
_S = {"type": "string"}
_LIST = {"type": "array", "items": {"type": "string"}}
SCHEMAS = {
    "客户": {"type": "object", "properties": {
        "company": _S, "website": _S, "country": _S, "business_type": _S, "categories": _LIST,
        "contacts": {"type": "array", "items": {"type": "object", "properties": {
            "name": _S, "title": _S, "email": _S, "phone": _S}, "required": ["name", "title", "email", "phone"]}},
        "stage": _S, "buyer_message": _S, "notes": _S},
        "required": ["company", "website", "country", "business_type", "categories", "contacts", "stage", "buyer_message", "notes"]},
    "产品": {"type": "object", "properties": {
        "code": _S, "name": _S, "category": _S, "material": _S, "moq": _S, "moq_custom": _S, "sizes": _S,
        "sample_terms": _S, "lead_time": _S, "customization": _S, "url": _S, "description": _S, "notes": _S},
        "required": ["code", "name", "category", "material", "moq", "moq_custom", "sizes", "sample_terms", "lead_time",
                     "customization", "url", "description", "notes"]},
    "询盘": {"type": "object", "properties": {
        "company": _S, "country": _S, "contact_name": _S, "email": _S, "website": _S, "product": _S, "quantity": _S,
        "material": _S, "deadline": _S, "destination": _S, "is_spam": {"type": "boolean"}, "spam_reason": _S,
        "missing": _LIST, "summary_zh": _S, "buyer_message": _S},
        "required": ["company", "country", "contact_name", "email", "website", "product", "quantity", "material",
                     "deadline", "destination", "is_spam", "spam_reason", "missing", "summary_zh", "buyer_message"]},
}

PROMPTS = {
    "客户": "下面是从阿里巴巴国际站后台、独立站后台或邮件里复制的一页客户资料。只提取原文明确写出的内容，没有写的填空字符串或空数组，不要猜，不要补全被掩码的邮箱或电话（原样保留掩码）。"
           "country 用中文国名；business_type 例如 品牌商/批发商/线下零售商/电商卖家/贸易公司；stage 只能是 未标记/询盘客户/样单客户/成交客户/复购客户 之一，看不出就填 未标记；"
           "buyer_message 是原文中买家自己写的询价内容（原文照抄，没有就空）。",
    "产品": "下面是从阿里巴巴国际站、独立站或资料里复制的一页毛衣/针织产品信息。只提取原文明确写出的内容，没有写的填空字符串，不要猜。"
           "category 只能是 成人/儿童/婴儿 或空；moq 是普通起订量，moq_custom 是定制起订量（写明哪类定制），两者不要混；"
           "价格、成本、客户名称不要提取。description 是这款产品的描述和卖点，用原文的语言整理成几句话，"
           "去掉价格、阿里巴巴/平台宣传语（Trade Assurance、Verified Supplier、Chat now 之类）、供应商联系方式和公司介绍，只留产品本身。",
    "询盘": "下面是一封买家询盘（可能来自阿里巴巴国际站、独立站表单或邮件）。只提取原文明确写出的内容，没有写的填空字符串，不要猜。"
           "missing 列出毛衣工厂报价前还缺的信息（例如 尺码表、颜色、各尺码数量、标签/包装要求、目的地、具体交期年份），用中文；"
           "is_spam 只有明显是推销、诈骗、群发广告或与采购无关时才为 true，并写 spam_reason；summary_zh 用一两句中文概括；buyer_message 原文照抄买家的话。",
}


def parse(kind, text, model=None):
    """返回 (结果 dict, 用的模型名)。网络入口只接受可完整分类的公开产品字段。"""
    if kind not in SCHEMAS:
        raise LLMError("不支持的导入类型：%s" % kind)
    config = None
    if isinstance(model, dict):
        if model.get("source") != "network" or not public_product_text(kind, text):
            raise LLMError("资料未通过公开产品校验，未发送")
        config = network_config(model.get("network"))
        model = config["model"]
        r = network_call({"kind": kind, "text": text}, config)
    else:
        model = model or DEFAULT_MODEL
        if is_cloud(model):
            raise LLMError("「%s」是云端模型，客户资料不能发到外网；请选本地模型" % model)
        verify_local_model(model)
        body = (strip_platform(text) if kind == "产品" else (text or ""))[:MAX_CHARS]
        payload = {"model": model, "stream": False, "think": False, "format": SCHEMAS[kind],
                   "options": {"temperature": 0, "num_ctx": 8192},
                   "messages": [{"role": "system", "content": PROMPTS[kind]}, {"role": "user", "content": body}]}
        r = _call("/api/chat", payload, timeout=TIMEOUT)
    content = ((r.get("message") or {}).get("content") or "").strip()
    try:
        out = json.loads(content)
    except ValueError:
        raise LLMError("模型返回的不是规定格式，未采用")
    if not isinstance(out, dict):
        raise LLMError("模型返回的不是规定格式，未采用")
    return clean(out), ("网络 %s / %s" % (urlparse(config["base_url"]).hostname,model) if config else model)


# 模型有时把“没写”填成 missing、N/A 等占位词；一律清空，免得被当成真实内容入库
PLACEHOLDERS = {"missing", "n/a", "na", "none", "null", "unknown", "not provided", "not specified", "not mentioned", "-",
                "无", "未知", "未提及", "未提供", "暂无", "空"}


def clean(v):
    if isinstance(v, dict):
        return {k: clean(x) for k, x in v.items()}
    if isinstance(v, list):
        return [y for y in (clean(x) for x in v) if y not in ("", None, {})]
    if isinstance(v, str):
        return "" if v.strip().lower() in PLACEHOLDERS else v.strip()
    return v


# ---------------------------------------------------------------- 本地规则（模型不可用时）
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
URL = re.compile(r"(?:https?://|www\.)[^\s<>\"'，。；、）)]+", re.I)


# ---------------------------------------------------------------- 抓网址 / 去平台内容
class FetchError(Exception):
    """抓不到或被平台拦住；界面提示改用书签按钮或复制粘贴。"""


FETCH_MAX = 5 * 1024 * 1024
WALL_SIGNS = ("_____tmd_____", "login_jump", "/punish/", "nocaptcha", "x5secdata", "slidercaptcha")


def fetch_url(url):
    """从本机抓一个公开网页，返回 (纯文本, 标题)。只允许 http/https。阿里会拦程序抓取，拦住就报 FetchError。"""
    import gzip
    u = (url or "").strip()
    if not re.match(r"^https?://", u, re.I):
        raise FetchError("网址要以 http:// 或 https:// 开头")
    req = Request(u, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8",
        "Accept-Encoding": "gzip"})
    try:
        with urlopen(req, timeout=30) as r:
            raw = r.read(FETCH_MAX + 1)
            if len(raw) > FETCH_MAX:
                raise FetchError("网页太大（超过 5 MB），请复制粘贴需要的部分")
            if (r.headers.get("Content-Encoding") or "").lower() == "gzip":
                raw = gzip.decompress(raw)
            ctype = r.headers.get("Content-Type") or ""
    except FetchError:
        raise
    except (URLError, OSError, ValueError) as e:
        raise FetchError("抓取失败：%s" % e)
    m = re.search(r"charset=([\w-]+)", ctype, re.I) or re.search(rb"charset=[\"']?([\w-]+)", raw[:4000], re.I)
    enc = (m.group(1) if isinstance(m.group(1), str) else m.group(1).decode("ascii", "ignore")) if m else "utf-8"
    try:
        h = raw.decode(enc, "ignore")
    except LookupError:
        h = raw.decode("utf-8", "ignore")
    if any(s in h for s in WALL_SIGNS) or ("alibaba.com" in u.lower() and len(h) < 5000):
        raise FetchError("这个网页不允许程序直接抓取（阿里巴巴会要求登录或验证）。请在自己的浏览器里打开它，点书签栏的“送入外贸工具”按钮，或复制粘贴。")
    tm = re.search(r"(?is)<title[^>]*>(.*?)</title>", h)
    title = html.unescape(re.sub(r"\s+", " ", tm.group(1))).strip() if tm else ""
    text = html_to_text(h)
    if len(text) < 200:
        raise FetchError("网页正文几乎是空的（内容可能要浏览器运行脚本才显示）。请在浏览器里打开后用“送入外贸工具”按钮或复制粘贴。")
    return text, title


# 阿里页面上和产品无关的平台内容：整行去掉。价格行也去掉（第一版不进价格）。
PLATFORM_LINE = re.compile(
    r"(?i)(trade assurance|verified supplier|alibaba\.com|alibaba group|chat now|contact supplier|send inquiry|start order|"
    r"add to cart|ready to ship|supplier'?s popular|you may also like|similar products|report suspicious|"
    r"protect(ion|s)? your (order|purchase)|secure payment|on-time (delivery|dispatch)|refund policy|"
    r"logistics|shipping (cost|fee)|get (shipping|latest price)|request (a )?quote|customer reviews?|"
    r"years? (on alibaba|supplier)|response (rate|time)|sign in|join free|my alibaba|help center|"
    r"all categories|featured selections|buyer central|sell on alibaba|cookie|privacy policy|terms of use|"
    r"(US ?\$|USD|€|£|¥|￥|RMB)\s*\d|\d\s*(USD|dollars?|/ ?pc|/ ?piece|/ ?set)\b|price|min\.? ?order:? *\$)")


def strip_platform(text):
    """按行去掉平台宣传、导航、价格行，保留产品内容。只是粗筛，最终由模型整理、人核对。"""
    keep = []
    for ln in (text or "").splitlines():
        s = ln.strip()
        if not s or len(s) < 2:
            continue
        if PLATFORM_LINE.search(s):
            continue
        keep.append(s)
    out, prev = [], None
    for s in keep:  # 去连续重复行
        if s != prev:
            out.append(s)
        prev = s
    return "\n".join(out)


_PRODUCT_LABELS = {
    "name": ("产品名称／款型", ("product title", "product name", "title", "name", "product type", "产品名称", "产品标题", "款型")),
    "category": ("人群", ("audience", "age group", "target audience", "人群", "适用人群")),
    "material": ("成分", ("material", "materials", "composition", "fiber content", "fibre content",
                        "fiber composition", "fibre composition", "fabric composition", "成分", "材质", "面料成分")),
    "sizes": ("尺码", ("size range", "size", "sizes", "size labels", "available sizes", "尺码范围", "尺码")),
    "moq": ("普通起订量", ("minimum order", "minimum order quantity", "ordinary moq", "regular moq",
                        "moq", "普通起订量", "起订量")),
    "moq_custom": ("定制起订量", ("customization minimum order", "customisation minimum order",
                            "customization moq", "custom moq", "定制起订量")),
    "sample_terms": ("样品条件", ("sample timing", "sample terms", "sample lead time", "样品条件", "打样周期")),
    "lead_time": ("大货交期", ("production timing", "production lead time", "bulk lead time", "大货交期", "生产周期")),
    "construction": ("针织组织", ("sheet.constructions", "construction", "constructions", "knit construction", "针织组织")),
    "gauge": ("针距", ("sheet.gauge", "gauge", "knitting gauge", "gauge (gg)", "针距", "针距（gg）")),
    "measurements": ("成衣测量", ("measurements", "garment measurements", "finished garment measurements", "成衣测量", "成衣尺寸")),
    "size_chart": ("尺码表", ("sheet.size chart", "size chart", "garment size chart", "成衣尺码表", "尺码表")),
    "net_weight": ("成衣净重", ("sheet.weight", "garment net weight", "garment weight", "finished garment weight", "net garment weight", "成衣净重", "成衣重量")),
}
_PRODUCT_KEYS = {alias: key for key, (_, aliases) in _PRODUCT_LABELS.items() for alias in aliases}
_HISTORICAL = re.compile(r"^(?:historical(?:\s+(?:source|record|data|specifications?))?|history|archived source|历史(?:来源|资料|记录|规格)?)(?:\s*[:：].*)?$", re.I)
_REVISION = re.compile(r"^(?:source revision|source version|来源版次|来源版本)\s*[:：]\s*(.+)$", re.I)
_ORDER_QUANTITY = re.compile(r"(?<![\d,.\-−])(?:[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d*)\s*(?:pieces?\b|pcs?\b|sets?\b|units?\b|件|套)", re.I)
_EMPTY_VALUES = {"", "-", "—", "null", "none", "n/a", "[]", "not specified", "not given", "not provided",
                 "unknown", "tbd", "未提供", "未说明", "待核"}
_DIMENSION = re.compile(r"\b(?:package|packaging|weight|measurement|dimensions?|size chart)\b|包装|测量|重量|尺码表|(?<=\d)\s*(?:cm|mm|kg|lbs?|g)\b|\d\s*[×x]\s*\d", re.I)
_SIZE_VALUE = re.compile(r"^(?:(?:US|UK|EU)(?:\s+(?:size|label)s?)?\s*[:：]?\s*)?(?:\d|X{0,4}[SL]\b|[ML]\b|one size\b|free size\b|custom(?:ized)?\b|均码|定制)", re.I)
_FIBRE = re.compile(r"\b(?:cotton|wool|cashmere|merino|mohair|nylon|acrylic|linen|silk|polyester|viscose|alpaca|spandex|polyamide)\b|棉|毛|羊绒|麻|丝|锦纶|腈纶|涤纶|氨纶", re.I)
_OPTION_LABEL = re.compile(r"\b(?:logo|packaging|graphic|season|gauge|material|labels?|colou?rs?|print(?:ing)?|embroidery)\b|定制|标识|包装|图案|材料|颜色|刺绣", re.I)
_PACKAGING = re.compile(r"\b(?:package|packaging|carton|gross|shipping weight)\b|包装|包裹|毛重|箱规", re.I)
_GAUGE_TEXT = re.compile(r"(?:\d+(?:\.\d+)?\s*[-–/]\s*)?\d+(?:\.\d+)?\s*[- ]?\s*(?:gg|gauge|针)", re.I)
_WEIGHT_TEXT = re.compile(r"(?<![\d.\-−])((?:0*\.\d+|\d+(?:\.\d+)?))\s*(?:kg|g|grams?|kilograms?|oz|lbs?|克|千克|公斤)\b", re.I)
_MEASURE = re.compile(r"\b(?:chest|bust|length|sleeve|waist|shoulder|width|hem|hips?|cm|mm|inches)\b|胸围|衣长|肩宽|袖长|厘米|寸", re.I)
_LENGTH_UNIT = re.compile(r"(?<![a-z])(?:cm|mm|inches|inch)(?![a-z])|(?<=\d)\s*in\b|\(in\)|厘米|毫米|英寸", re.I)
_BODY_DIMENSION = re.compile(r"\b(?:chest|bust|length|sleeve|waist|shoulder|width|hem|hips?)\b|胸围|衣长|肩宽|袖长|下摆|腰围|臀围", re.I)
_NUMBER_CELL = re.compile(r"\d+(?:\.\d+)?")
_SIZE_CELL = re.compile(r"(?:X{0,4}[SL]|M|\d+(?:\.\d+)?[MY]?)", re.I)
_REGION = re.compile(r"(?:US|UK|EU)", re.I)
_WEIGHT_UNIT_LABEL = re.compile(r"[(（](kg|g|grams?|kilograms?|oz|lbs?|克|千克|公斤)[)）]$", re.I)
_EXPLICIT_NET = re.compile(r"\b(?:net\s+(?:garment\s+)?weight|garment\s+net\s+weight)\b|成衣净重|净重", re.I)
_AGE_GROUPS = {
    "婴儿": re.compile(r"\b(?:baby|babies|infant[s]?|newborn[s]?)\b|婴儿|婴幼儿", re.I),
    "儿童": re.compile(r"\b(?:kids?|children|child|girls?|boys?)\b|儿童|童装", re.I),
    "成人": re.compile(r"\b(?:adults?|wom[ae]n(?:s)?|m[ae]n(?:s)?|ladies)\b|成人|男款|女款", re.I),
}


def _product_label(raw):
    label = raw.strip().casefold().removeprefix("specs.").replace("_", " ")
    label = _WEIGHT_UNIT_LABEL.sub("", label).rstrip()
    return _PRODUCT_KEYS.get(re.sub(r"\s*[(（](?:cm|mm|in|inches|厘米|毫米|英寸)[)）]$", "", label))


# 仅放行可按封闭词表或规格格式完整识别的值，不把自由描述或未分类部分交给网络模型。
_PUBLIC_VALUES = {
    "name": r"(?:(?:baby|kids?|children|women|men|cotton|wool|knit|knitted|cashmere) ){0,5}(?:sweater|cardigan|pullover|romper|blanket)s?|(?:成人|婴儿|儿童|纯棉|羊毛|羊绒|针织){0,4}(?:毛衣|开衫|套头衫|连体衣|毛毯)",
    "category": r"成人|儿童|婴儿|adults?|kids?|children|baby|infants?",
    "material": r"(?:(?:100|[1-9]\d?)%\s*)?(?:organic cotton|cotton|wool|cashmere|merino wool|linen|silk|nylon|acrylic|polyester|纯棉|棉|羊毛|羊绒|麻|丝|锦纶|腈纶|涤纶)",
    "sizes": r"(?:X{0,3}[SL]|M|均码)(?:\s*[,，/、-]\s*(?:X{0,3}[SL]|M)){0,8}",
    "gauge": r"[1-9]\d?\s*(?:gg|针)",
}


def public_product_text(kind, text):
    """整份原文先分类，再按固定字段重建。任一行未知、混合或重复就整份留在本机。"""
    if kind != "产品" or not isinstance(text, str) or len(text) > MAX_CHARS:
        return ""
    fields = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = re.split(r"[:：]", line, maxsplit=1)
        if len(parts) != 2:
            return ""
        key, value = _PRODUCT_KEYS.get(parts[0].strip().lower()), parts[1].strip()
        if (key not in _PUBLIC_VALUES or key in fields
                or not re.fullmatch(_PUBLIC_VALUES[key], value, re.I | re.ASCII)):
            return ""
        fields[key] = value
    return "\n".join("%s: %s" % (key, value) for key, value in fields.items())


def _custom_option(line):
    parts = re.split(r"[:：]", line, maxsplit=1)
    return (len(parts) == 2 and not parts[0].startswith("specs.") and _OPTION_LABEL.search(parts[0])
            and _product_label(parts[0]) in (None, "material") and _ORDER_QUANTITY.search(parts[1]))


def _table_cells(line):
    return [cell.strip() for cell in re.split(r"[|,;，\t]", line.strip("| "))]


def _region_columns(cells):
    return len(set(cell.upper() for cell in cells)) >= 2 and all(_REGION.fullmatch(cell) for cell in cells)


def _valid_dimensions(key, value, label):
    rows = [_table_cells(line) for line in value.splitlines()]
    for i, row in enumerate(rows):
        if _region_columns(row):
            return key == "size_chart" and any(len(data) == len(row) and all(_SIZE_CELL.fullmatch(x) for x in data)
                                               for data in rows[i + 1:])
    region_sizes = re.findall(r"\b(US|EU|UK)\s*[:：]?\s*(?:\d+(?:\.\d+)?|X{0,4}[SL]|M)\b", value, re.I)
    if len(set(x.upper() for x in region_sizes)) >= 2:
        return key == "size_chart" and "|" in value
    if not (_LENGTH_UNIT.search(value) or _LENGTH_UNIT.search(label)):
        return False
    # A numeric garment measurement is distinct from an age code or a US size in parentheses.
    if _BODY_DIMENSION.search(value) and re.search(r"(?<![\w(])\d+(?:\.\d+)?(?=\s*(?:[|,;\s]|$|cm|mm|in\b|inches|厘米|毫米))", value, re.I):
        return True
    if key == "measurements":
        return bool(_NUMBER_CELL.fullmatch(value) and _LENGTH_UNIT.search(label)
                    or re.search(r"(?<![\w(])\d+(?:\.\d+)?\s*(?:cm|mm|inch(?:es)?|in)\b|\d+\s*(?:厘米|毫米|英寸)", value, re.I))
    return any(len(row) >= 2 and _SIZE_CELL.fullmatch(row[0]) and all(_NUMBER_CELL.fullmatch(x) for x in row[1:])
               and "|" in line for row, line in zip(rows, value.splitlines()))


def _is_wrapped_value(key, line):
    if not line:
        return False
    if _custom_option(line):
        return key == "moq_custom"
    if _product_label(re.split(r"[:：]", line, maxsplit=1)[0]):
        return False
    if key in ("measurements", "size_chart"):
        if _PACKAGING.search(line):
            return False
        if key == "measurements":
            return bool(_MEASURE.search(line) and re.search(r"\d", line))
        return bool(_region_columns(_table_cells(line))
                    or re.search(r"[|\t;,，]", line) and (_MEASURE.search(line) or re.search(r"\d", line))
                    or re.match(r"^(?:XS|S|M|L|XL|\d+[MY])\s*[:：]", line, re.I) and re.search(r"\d", line))
    if key == "net_weight":
        return not _PACKAGING.search(line) and _WEIGHT_TEXT.fullmatch(line)
    if key == "gauge":
        return _GAUGE_TEXT.fullmatch(line)
    if key in ("sample_terms", "lead_time"):
        return not _PACKAGING.search(line) and re.search(r"\b(?:days?|weeks?|deposit|payment|quantities|excludes)\b|天|周|定金|付款", line, re.I)
    if key == "category":
        return any(rx.search(line) for rx in _AGE_GROUPS.values())
    if key == "name":
        return not _PACKAGING.search(line) and ":" not in line and re.search(r"\b(?:sweater|knit|jumper|pullover|cardigan|dress|vest|top|set)\b|衫|裙|套装", line, re.I)
    if key == "construction":
        return re.fullmatch(r"\[.*\]|(?:jacquard|pointelle|rib|cable|jersey|intarsia|stripe|提花|绞花|镂空|罗纹)(?:\s*[,、/]\s*\w+)*", line, re.I)
    if key == "sizes":
        return not _DIMENSION.search(line) and _SIZE_VALUE.match(line)
    if ":" in line or "：" in line or _product_label(line):
        return False
    if key in ("moq", "moq_custom"):
        return _ORDER_QUANTITY.match(line)
    return not _DIMENSION.search(line) and (_FIBRE.search(line) or re.search(r"\d\s*[%％]", line))


def _historical_sizes(lines, start):
    """Return source excerpts, including their positions, for a reviewer of a missing current size."""
    group = ""
    notes = []
    for i in range(start, len(lines)):
        label = lines[i]
        if label.casefold() in ("attributes", "purchase", "属性", "购买"):
            group = label
            continue
        if label.casefold() not in ("size", "sizes", "size range", "age", "尺码", "年龄"):
            continue
        end = i + 1
        while end < len(lines) and re.match(r"^(?:\d|(?:XXS|XS|S|M|L|X{1,4}L)\b)", lines[end], re.I):
            end += 1
        if end > i + 1:
            notes.append("历史尺码（%s）：L%d–L%d %s: %s" %
                         (group or "来源摘录", i + 1, end, label, " / ".join(lines[i + 1:end])))
    return notes


def _product_specs(text):
    """Read explicitly labelled current fields; retain exact wording and auditable line numbers."""
    lines = [line.strip() for line in (text or "").splitlines()]
    history = next((i for i, line in enumerate(lines) if _HISTORICAL.fullmatch(line)), len(lines))
    found = {key: [] for key in _PRODUCT_LABELS}
    revision = ""
    title_source = ""
    consumed = -1
    for i, line in enumerate(lines[:history]):
        if i <= consumed:
            continue
        version = _REVISION.fullmatch(line)
        if version:
            revision = version[1]
            continue
        if line.lower().startswith("title source:"):
            title_source = line.partition(":")[2].strip()
            continue
        parts = re.split(r"\s*[:：]\s*", line, maxsplit=1)
        key = _product_label(parts[0])
        if not key:
            continue
        end = i
        value = parts[1] if len(parts) == 2 else ""
        if not value and i + 1 < history and _is_wrapped_value(key, lines[i + 1]):
            end, value = i + 1, lines[i + 1]
        elif not value and i + 1 < history and _NUMBER_CELL.fullmatch(lines[i + 1]) and (
                key == "net_weight" and _WEIGHT_UNIT_LABEL.search(parts[0])
                or key == "measurements" and _LENGTH_UNIT.search(parts[0])):
            end, value = i + 1, lines[i + 1]
        if key in ("moq_custom", "measurements", "size_chart", "lead_time", "sample_terms") and value:
            while end + 1 < history:
                next_line = lines[end + 1]
                more = _custom_option(next_line) if key == "moq_custom" else _is_wrapped_value(key, next_line)
                if not more:
                    break
                end += 1
                value += ("; " if key == "moq_custom" else "\n") + next_line
        consumed = end
        raw = value
        if value.casefold() in _EMPTY_VALUES or (key in ("moq", "moq_custom") and not _ORDER_QUANTITY.search(value)):
            value = ""
        if (key in ("material", "sizes") and _DIMENSION.search(value)) or (key == "material" and _ORDER_QUANTITY.fullmatch(value)):
            value = ""
        if key in ("measurements", "net_weight", "size_chart") and (
                _PACKAGING.search(value) or not re.search(r"\d", value)):
            value = ""
        if key in ("measurements", "size_chart") and not _valid_dimensions(key, value, parts[0]):
            value = ""
        if key == "measurements" and _NUMBER_CELL.fullmatch(value):
            value += " " + _LENGTH_UNIT.search(parts[0])[0].strip("()")
        if key == "net_weight":
            unit = _WEIGHT_UNIT_LABEL.search(parts[0])
            if unit and _NUMBER_CELL.fullmatch(value):
                value += " " + unit[1]
            weight = _WEIGHT_TEXT.search(value)
            generic = parts[0].lower().startswith("sheet.weight")
            if not weight or not any(digit in "123456789" for digit in weight[1]) or (generic and not _EXPLICIT_NET.search(value)):
                value = ""
        if key == "gauge" and not (_GAUGE_TEXT.fullmatch(value)
                                   or "gg" in parts[0].lower() and re.fullmatch(r"\d+(?:\.\d+)?", value)):
            value = ""
        if key == "construction" and value.startswith("["):
            try:
                items = json.loads(value)
                value = ", ".join(items) if isinstance(items, list) and all(isinstance(x, str) for x in items) else ""
            except ValueError:
                value = ""
        if key == "category":
            groups = [group for group, pattern in _AGE_GROUPS.items() if pattern.search(value)]
            value = groups[0] if len(groups) == 1 else ""
        locator = "L%d" % (i + 1) if end == i else "L%d–L%d" % (i + 1, end + 1)
        cite = locator + " " + " / ".join(lines[i:end + 1])
        source = title_source if key == "name" and title_source else revision
        found[key].append(dict(value=value, raw=raw, label=parts[0], revision=source, line_start=i+1,
                               line_end=end+1, locator=f"{source} · {locator}" if source else locator, cite=cite))
        if key == "name" and title_source:
            found[key][-1]["source_ref"] = title_source

    titles = {entry["value"] for entry in found["name"]}
    if len(titles) == 1:
        groups = [group for group, pattern in _AGE_GROUPS.items() if pattern.search(next(iter(titles)))]
        if len(groups) == 1:
            found["category"].append(dict(found["name"][0], value=groups[0], basis="title"))
    fields, notes, evidence = {}, [], {}
    for key, (name, _) in _PRODUCT_LABELS.items():
        entries = found[key]
        values = {entry["value"] for entry in entries}
        fields[key] = next(iter(values)) if len(values) == 1 else ""
        for entry in entries:
            scope = "（%s）" % entry["revision"] if entry["revision"] else ""
            notes.append("%s依据%s：%s" % (name, scope, entry["cite"]))
        fact = dict(entries[0]) if entries else dict(raw="", label="", revision=revision, line_start=None,
                                                      line_end=None, locator=f"{revision} · 当前来源段（字段未列出）")
        if fields[key]:
            state, reason = "present", "来源标题明示适用人群。" if fact.get("basis") == "title" else ""
        elif not entries:
            state, reason = "missing", "当前来源未列出此字段，留空待核。"
        elif len(values) > 1:
            state, reason = "conflict", "当前来源有多个不同原值，留空待核。"
            fact["alternatives"] = entries
        elif any(item["raw"].casefold() not in _EMPTY_VALUES for item in entries):
            state, reason = "invalid", "当前原文不能确定该字段的值，留空待核。"
            if key == "net_weight" and fact["label"].lower().startswith("sheet.weight"):
                reason = "原重量栏未提供可确定的成衣净重及单位，留空待核。"
        else:
            state, reason = "blank", "当前规格未给出有效%s，留空待核。" % name
        if reason and (entries or history < len(lines)):
            notes.append("%s：%s" % (name, reason))
        if fields[key] and key in ("sample_terms", "lead_time"):
            reason = "来源估时，订单条件及实际交期待核。"
            if not re.search(r"\b(?:after|upon|from|following)\b|后|起算", fields[key], re.I):
                reason += "来源未写起算节点。"
        fact.update(value=fields[key], state=state, reason=reason)
        evidence[key] = fact
    if not fields["sizes"]:
        notes.extend(_historical_sizes(lines, history))
    for option in dict.fromkeys(re.findall(r"(?:^|[;；])\s*(season|gauge)\s*[:：]", fields["moq_custom"], re.I)):
        notes.append("定制起订量：来源选项 %s，服务适用范围待核。" % option)
    fields["notes"] = "\n".join(notes)
    fields["field_evidence"] = evidence
    return fields


def rule_parse(kind, text):
    """从原文提取邮箱、网址和明确标注的产品规格供人工核对。"""
    emails = list(dict.fromkeys(EMAIL.findall(text or "")))
    urls = [u.rstrip(".,;") for u in dict.fromkeys(URL.findall(text or ""))]
    site = next((u for u in urls if "alibaba.com" not in u.lower()), "")
    if kind == "客户":
        return {"company": "", "website": site, "country": "", "business_type": "", "categories": [],
                "contacts": [{"name": "", "title": "", "email": e, "phone": ""} for e in emails[:5]],
                "stage": "未标记", "buyer_message": "", "notes": ""}
    if kind == "产品":
        return {"code": "", **_product_specs(text), "customization": "", "url": urls[0] if urls else "",
                "description": ""}
    return {"company": "", "country": "", "contact_name": "", "email": emails[0] if emails else "", "website": site,
            "product": "", "quantity": "", "material": "", "deadline": "", "destination": "", "is_spam": False,
            "spam_reason": "", "missing": [], "summary_zh": "", "buyer_message": ""}
