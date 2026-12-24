"""Serve the marketing application on this office LAN using the workbench employee session."""
from contextlib import closing
import http.client
from http.cookies import CookieError, SimpleCookie
from ipaddress import IPv4Address, IPv4Network
import json
from pathlib import Path
import re
import ssl
import threading
from urllib.parse import urlsplit

import core
import server

LAN_IP = "192.168.31.186"
LAN_PORT = 8796
OFFICE = IPv4Network("192.168.31.0/24")
AUTH_PORT = 8784
AUTH_PATH = "/api/marketing/collector-session"
AUTH_URL = f"https://{LAN_IP}:{AUTH_PORT}/desk"
AUTH_LABELS = {"caolinna": "曹林娜", "caofei": "曹飞", "dean": "Dean"}
TLS_FILES = Path("I:/AI/CodexProjects/商品图视频流水线/09_日志与备份/命名工具/https")
MAINTENANCE = {"/api/backup", "/api/backups", "/api/seed-demo", "/api/fetch-url", "/api/intake"}
LOGIN_PAGE = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>外贸营销 · 员工登录</title>
<main><h1>外贸营销工具</h1><p>请先使用公司工作台的员工账号登录。登录后回到本页，再打开营销工具。</p>
<p><a href="{AUTH_URL}" target="_blank" rel="noopener noreferrer">登录公司工作台</a></p>
<p><a href="/#sweaters">重新打开营销工具</a></p></main></html>""".encode()


def tls_contexts():
    outbound = ssl.create_default_context()
    ca = (TLS_FILES / "局域网根证书.cer").read_bytes()
    outbound.load_verify_locations(cadata=ca.decode("ascii") if ca.startswith(b"-----BEGIN") else ca)
    inbound = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    inbound.minimum_version = ssl.TLSVersion.TLSv1_2
    inbound.load_cert_chain(TLS_FILES / "server.pem", TLS_FILES / "server-key.pem")
    return inbound, outbound


def employee_for(cookie_header, trust):
    cookie = SimpleCookie()
    try:
        cookie.load(cookie_header)
    except CookieError:
        return None
    sid = cookie.get("naming_session")
    if sid is None or not re.fullmatch(r"[A-Za-z0-9_-]{16,160}", sid.value):
        return None
    with closing(http.client.HTTPSConnection(LAN_IP, AUTH_PORT, context=trust, timeout=4)) as auth:
        auth.request("GET", AUTH_PATH, headers={"Cookie": "naming_session=" + sid.value, "Accept": "application/json"})
        r = auth.getresponse()
        if r.status in (401,403):
            return None
        if r.status != 200 or r.headers.get_content_type() != "application/json":
            raise OSError("员工登录服务暂不可用")
        payload = r.read(4097)
        if len(payload) > 4096:
            raise ValueError("员工登录服务响应过长")
        who = json.loads(payload)
        username = who.get("user") if isinstance(who, dict) else None
        return AUTH_LABELS.get(username) if isinstance(username, str) else None


class OfficeServer(server.Server):
    def verify_request(self, request, client_address):
        request.settimeout(15)
        return IPv4Address(client_address[0]) in OFFICE


class OfficeHandler(server.Handler):
    def _local_origin(self, write):
        authority = f"{LAN_IP}:{self.server.server_port}"
        origins = self.headers.get_all("Origin") or []
        return self.headers.get_all("Host") == [authority] and (
            origins == ["https://" + authority] or not write and not origins)

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; "
                         "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        super().end_headers()

    def _handle(self, method):
        write = method in ("POST", "PUT")
        self.close_connection = True
        if not self._local_origin(write):
            return self._send(403, {"error":"请从公司内网营销入口访问"})
        path = urlsplit(self.path).path
        if not re.fullmatch(r"/(?:|index\.html|app\.js|api/[A-Za-z0-9_/-]+)", path) or self.path.startswith("//"):
            return self._send(404, {"error":"未找到入口"})
        sizes = self.headers.get_all("Content-Length") or []
        if self.headers.get("Transfer-Encoding") or len(sizes)>1 or sizes and not re.fullmatch(r"[0-9]{1,8}",sizes[0]):
            return self._send(400, {"error":"请求格式无效"})
        size = int(sizes[0]) if sizes else 0
        if size > 4*1024*1024:
            return self._send(413, {"error":"本次资料超过 4 MiB，请分批提交"})
        if (write and self.headers.get_content_type() != "application/json") or (not write and size):
            return self._send(400, {"error":"请从员工页面提交 JSON 表单"})
        try:
            self.employee = employee_for(self.headers.get("Cookie",""), self.server.workbench_trust)
        except (OSError, ValueError, http.client.HTTPException):
            return self._send(503, {"error":"暂时无法验证工作台登录，请稍后刷新"})
        if not self.employee:
            if not write and path in ("/", "/index.html"):
                return self._send(401, LOGIN_PAGE, "text/html; charset=utf-8")
            return self._send(401, {"error":"请先登录公司工作台，再刷新营销工具"})
        if path in MAINTENANCE or write and path in ("/api/llm", "/api/settings"):
            return self._send(403, {"error":"该维护功能仅限服务器本机"})
        if path == "/api/llm":
            return self._send(200, {"source":"local","enabled":False,"available":False,"models":[],"note":"内网员工入口使用本地规则"})
        super()._handle(method)


def main():
    from inquiry_runtime import bridge
    def workbench_config():
        config=bridge('marketing',AUTH_LABELS)
        if config and config['scope_mode']=='all_eligible':
            config['desk_url']=AUTH_URL
        return config
    core.WORKBENCH=workbench_config
    tls, trust = tls_contexts()
    data = Path(server.DATA_DIR) / "marketing.db"
    if not data.is_file():
        raise RuntimeError("正式营销业务库缺失，已停止启动")
    with server.Server(("127.0.0.1", 8765), server.Handler) as local, OfficeServer((LAN_IP, LAN_PORT), OfficeHandler) as office:
        office.socket = tls.wrap_socket(office.socket, server_side=True, do_handshake_on_connect=False)
        office.workbench_trust = trust
        with closing(core.connect(str(data))) as conn:
            server.CONN = conn
            server.daily_backup()
            server.log(f"正式营销 v1.2 已开通本机 8765 与员工 HTTPS {LAN_IP}:{LAN_PORT}")
            worker = threading.Thread(target=local.serve_forever, name="marketing-local", daemon=True)
            worker.start()
            try:
                office.serve_forever()
            finally:
                local.shutdown()
                worker.join()


if __name__ == "__main__":
    main()
