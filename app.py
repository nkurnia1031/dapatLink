"""getlink web: /?url=https://vuotlink.im/<alias>

Menjalankan loop request (maks MAX_ATTEMPTS). Semua hasil ditampilkan sebagai HTML,
tetapi jika ditemukan URL dengan host ez4short.com / *.ez4short.com langsung redirect.
"""
import html
import ipaddress
import socket
from urllib.parse import parse_qs, unquote, urljoin, urlparse, quote

import requests
from bs4 import BeautifulSoup
from flask import Flask, redirect, request, Response

MAX_ATTEMPTS = 10
ALLOWED_PORTS = {None, 80, 443}
BLOCKED_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home", ".corp", ".onion")
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

app = Flask(__name__)


def is_ez4short(url: str) -> bool:
    host = urlparse(url).hostname or ""
    return host == "ez4short.com" or host.endswith(".ez4short.com")


def extract_alias(raw_url: str) -> str:
    parsed = urlparse(raw_url)
    qs_code = parse_qs(parsed.query).get("code", [None])[0]
    if qs_code:
        return qs_code
    segments = [s for s in parsed.path.split("/") if s]
    return unquote(segments[-1]) if segments else ""


def extract_ad_form_data(page: str):
    inp = BeautifulSoup(page, "html.parser").find("input", attrs={"name": "ad_form_data"})
    return str(inp["value"]) if inp and inp.get("value") else None


def _ip_is_internal(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return True
    if getattr(a, "ipv4_mapped", None):
        a = a.ipv4_mapped
    return (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast
            or a.is_reserved or a.is_unspecified or not a.is_global)


def is_internal_host(host: str) -> bool:
    """True jika host menunjuk ke alamat internal/lokal (atau tidak bisa diverifikasi)."""
    host = (host or "").strip("[]").lower().rstrip(".")
    if not host or host == "localhost" or host.endswith(BLOCKED_SUFFIXES) or "." not in host and ":" not in host:
        return True
    try:
        ipaddress.ip_address(host.split("%")[0])
        return _ip_is_internal(host)
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return True
    return not infos or any(_ip_is_internal(i[4][0]) for i in infos)


def allowed(url: str) -> bool:
    """Semua host eksternal boleh; internal (localhost, IP privat, dsb) ditolak."""
    try:
        p = urlparse(url)
        port = p.port
    except ValueError:
        return False
    if p.scheme not in ("http", "https") or port not in ALLOWED_PORTS or p.username or p.password:
        return False
    return not is_internal_host(p.hostname or "")


def safe_get(session, url, max_redirects=5):
    """GET dengan redirect manual; setiap hop harus tetap di host yang diizinkan."""
    for _ in range(max_redirects + 1):
        if not allowed(url):
            raise ValueError(f"Host tidak diizinkan: {urlparse(url).hostname}")
        resp = session.get(url, timeout=30, allow_redirects=False)
        if resp.is_redirect and resp.headers.get("Location"):
            url = urljoin(url, resp.headers["Location"])
            continue
        resp.raise_for_status()
        return resp
    raise ValueError("Terlalu banyak redirect")


def resolve(page_url: str):
    """Return (log_lines, redirect_url|None)."""
    log = []
    with requests.Session() as s:
        s.headers.update(HEADERS)
        s.headers["Referer"] = page_url
        get_resp = safe_get(s, page_url)
        alias = extract_alias(get_resp.url) or extract_alias(page_url)
        if not alias:
            raise ValueError("Alias tidak ditemukan dari URL.")
        ad_form_data = extract_ad_form_data(get_resp.text)
        u = urlparse(get_resp.url)
        origin = f"{u.scheme}://{u.netloc}"
        post_url = f"{origin}/links/gosl/?alias={quote(alias, safe='')}"
        log.append(f"Alias: {alias}")

        for attempt in range(1, MAX_ATTEMPTS + 1):
            payload = {"ad_form_data": ad_form_data} if ad_form_data else {}
            try:
                r = s.post(
                    post_url, data=payload if payload else "",
                    headers={"Content-Type": "application/x-www-form-urlencoded",
                             "X-Requested-With": "XMLHttpRequest", "Accept": "application/json",
                             "Origin": origin, "Referer": get_resp.url},
                    timeout=30, allow_redirects=False)
                r.raise_for_status()
                js = r.json()
            except Exception as err:
                log.append(f"[{attempt}/{MAX_ATTEMPTS}] Error: {err}")
                continue
            data = js.get("data") if isinstance(js, dict) and isinstance(js.get("data"), dict) else js
            if not isinstance(data, dict):
                log.append(f"[{attempt}/{MAX_ATTEMPTS}] Format JSON tidak sesuai")
                continue
            if data.get("turn_off_get_link") or data.get("is_exhausted"):
                log.append(f"[{attempt}/{MAX_ATTEMPTS}] Exhausted: "
                           f"{data.get('exhausted_message') or data.get('message') or 'Link habis'}")
                break
            raw = data.get("url") if isinstance(data.get("url"), str) else ""
            log.append(f"[{attempt}/{MAX_ATTEMPTS}] {raw or '(URL kosong)'}")
            if not raw.strip():
                continue
            full = urljoin(origin, raw.strip())
            inner = parse_qs(urlparse(full).query).get("url", [None])[0]
            for cand in (full, urljoin(origin, inner) if inner else None):
                if cand and is_ez4short(cand):
                    log.append(f"Target ez4short ditemukan: {cand}")
                    return log, cand
    return log, None


PAGE = """<!doctype html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>getlink</title>
<style>body{{font-family:system-ui,sans-serif;max-width:820px;margin:2rem auto;padding:0 1rem}}
pre{{background:#111;color:#ddd;padding:1rem;border-radius:8px;overflow:auto;white-space:pre-wrap;word-break:break-all}}
input[type=text]{{width:75%;padding:.5rem}}</style></head><body>
<h2>getlink</h2>
<form method="get" action="/"><input type="text" name="url" value="{value}" placeholder="https://vuotlink.im/xxxx">
<button>Cari</button></form>{body}</body></html>"""


@app.get("/")
def index():
    url = (request.args.get("url") or "").strip()
    if not url:
        return PAGE.format(value="", body="")
    value = html.escape(url, quote=True)
    if not allowed(url):
        body = "<p>URL tidak valid atau menuju alamat internal (hanya http/https ke host eksternal, port 80/443).</p>"
        return Response(PAGE.format(value=value, body=body), status=400, mimetype="text/html")
    try:
        log, target = resolve(url)
    except Exception as err:
        body = f"<pre>{html.escape(str(err))}</pre>"
        return Response(PAGE.format(value=value, body=body), status=502, mimetype="text/html")
    if target:
        return redirect(target, code=302)
    lines = "\n".join(html.escape(x) for x in log)
    body = f"<p>Tidak ditemukan link ez4short setelah {MAX_ATTEMPTS} percobaan.</p><pre>{lines}</pre>"
    return PAGE.format(value=value, body=body)


BOOKMARKLET = ("javascript:(function(){location.href='https://getlink.naufix.space/?url='"
               "+encodeURIComponent(location.href);})();")


@app.get("/bookmarklet")
def bookmarklet():
    body = (f'<p>Seret tombol ini ke bookmark bar:</p><p><a href="{html.escape(BOOKMARKLET, quote=True)}" '
            'style="padding:.5rem 1rem;background:#2563eb;color:#fff;border-radius:6px;text-decoration:none">'
            'getlink</a></p><p>Lalu klik di halaman yang ingin diproses.</p>'
            f'<pre>{html.escape(BOOKMARKLET)}</pre>')
    return PAGE.format(value="", body=body)


if __name__ == "__main__":
    app.run("127.0.0.1", 8095)
