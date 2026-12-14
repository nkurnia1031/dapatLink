"""getlink web: /?url=https://vuotlink.im/<alias>

Menjalankan loop request (maks MAX_ATTEMPTS). Semua hasil ditampilkan sebagai HTML,
tetapi jika ditemukan URL dengan host ez4short.com / *.ez4short.com langsung redirect.
"""
import html
import ipaddress
import json
import os
import socket
import time
from urllib.parse import parse_qs, unquote, urljoin, urlparse, quote

import requests
from bs4 import BeautifulSoup
from flask import Flask, redirect, request, Response, stream_with_context

MAX_ATTEMPTS = 10
ALLOWED_PORTS = {None, 80, 443}
BROWSER_URL = os.environ.get("BROWSER_URL", "").rstrip("/")
BROWSER_TOKEN = os.environ.get("BROWSER_TOKEN", "")
TOR_PROXY = os.environ.get("TOR_PROXY", "socks5h://127.0.0.1:9050")
BLOCKED_SUFFIXES = (".local", ".localhost", ".internal", ".lan", ".home", ".corp", ".onion")
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

app = Flask(__name__)


STAGE2_DOMAINS = ("ez4short.com", "droplink.co")


def is_ez4short(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return any(host == d or host.endswith(f".{d}") for d in STAGE2_DOMAINS)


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


def steps(page_url: str):
    """Generator event proses. Yield (level, pesan); event akhir: ("found", url) atau ("end", None)."""
    yield "info", "Memvalidasi URL…"
    yield "info", ("Menghubungi situs tujuan lewat Tor. Langkah ini bisa memakan waktu "
                   "10-60 detik, mohon tunggu…")
    with requests.Session() as s:
        if TOR_PROXY:
            s.proxies.update({"http": TOR_PROXY, "https": TOR_PROXY})
        s.headers.update(HEADERS)
        s.headers["Referer"] = page_url
        try:
            get_resp = safe_get(s, page_url)
        except Exception as err:
            yield "error", f"Gagal membuka halaman awal: {err}"
            yield "end", None
            return
        yield "ok", f"Halaman awal terbuka (HTTP {get_resp.status_code})"
        alias = extract_alias(get_resp.url) or extract_alias(page_url)
        if not alias:
            yield "error", "Alias tidak ditemukan dari URL."
            yield "end", None
            return
        ad_form_data = extract_ad_form_data(get_resp.text)
        u = urlparse(get_resp.url)
        origin = f"{u.scheme}://{u.netloc}"
        post_url = f"{origin}/links/gosl/?alias={quote(alias, safe='')}"
        yield "ok", f"Alias: {alias}" + ("" if ad_form_data else " (ad_form_data tidak ditemukan)")

        for attempt in range(1, MAX_ATTEMPTS + 1):
            tag = f"Percobaan {attempt}/{MAX_ATTEMPTS}"
            yield "info", f"{tag}: mengirim permintaan…"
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
                yield "warn", f"{tag}: gagal ({err}). Lanjut ke percobaan berikutnya"
                continue
            data = js.get("data") if isinstance(js, dict) and isinstance(js.get("data"), dict) else js
            if not isinstance(data, dict):
                yield "warn", f"{tag}: format JSON tidak sesuai"
                continue
            if data.get("turn_off_get_link") or data.get("is_exhausted"):
                msg = data.get("exhausted_message") or data.get("message") or "Link habis"
                yield "error", f"{tag}: Exhausted: {msg}"
                break
            raw = data.get("url") if isinstance(data.get("url"), str) else ""
            if not raw.strip():
                yield "warn", f"{tag}: URL kosong"
                continue
            yield "info", f"{tag}: {raw}"
            full = urljoin(origin, raw.strip())
            inner = parse_qs(urlparse(full).query).get("url", [None])[0]
            for cand in (full, urljoin(origin, inner) if inner else None):
                if cand and is_ez4short(cand):
                    yield "ok", f"Target ez4short ditemukan: {cand}"
                    yield "found", cand
                    return
        else:
            yield "warn", f"Selesai {MAX_ATTEMPTS} percobaan, link ez4short tidak ditemukan"
    yield "end", None



def solve_browser(ez_url: str):
    """Panggil browser service (worker5) untuk menyelesaikan tahap 2 (ez4short -> tujuan akhir)."""
    headers = {"Accept": "application/x-ndjson"}
    if BROWSER_TOKEN:
        headers["Authorization"] = f"Bearer {BROWSER_TOKEN}"
    yield "info", f"Memulai tahap 2 di browser service untuk {ez_url}…"
    with requests.post(
        f"{BROWSER_URL}/solve",
        json={"url": ez_url},
        headers=headers,
        stream=True,
        timeout=360,
    ) as r:
        r.raise_for_status()
        for line in r.iter_lines(decode_unicode=True):
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            kind = ev.get("kind", "info")
            msg = ev.get("msg")
            if kind == "end":
                break
            yield kind, msg



def browser_healthy() -> bool:
    """Cek apakah browser service tahap 2 (worker5) aktif dan sehat."""
    if not BROWSER_URL:
        return False
    try:
        r = requests.get(f"{BROWSER_URL}/health", timeout=4)
        return r.status_code == 200 and bool(r.json().get("ok"))
    except Exception:
        return False


def steps_combined(page_url: str):
    """Tahap 1 (shortlink -> ez4short) + Tahap 2 (ez4short -> tujuan akhir jika browser service sehat)."""
    ez_url = page_url if is_ez4short(page_url) else None
    if not ez_url:
        for kind, msg in steps(page_url):
            if kind == "found":
                ez_url = msg
                break
            if kind == "end":
                yield "end", None
                return
            yield kind, msg
    if not ez_url:
        yield "end", None
        return
    if not browser_healthy():
        yield "info", "Browser service tahap 2 tidak aktif, langsung mengalihkan ke ez4short…"
        yield "found", ez_url
        yield "end", None
        return
    yield "ok", "Browser service tahap 2 aktif, melanjutkan proses…"
    final_url = None
    try:
        for kind, msg in solve_browser(ez_url):
            if kind == "found":
                final_url = msg
                break
            yield kind, msg
    except Exception as err:
        yield "warn", f"Tahap 2 gagal ({err}), fallback ke ez4short…"
    yield "found", final_url or ez_url
    yield "end", None

def resolve(page_url: str):
    """Versi non-streaming: return (log_lines, redirect_url|None)."""
    log, target = [], None
    for kind, msg in steps_combined(page_url):
        if kind == "found":
            target = msg
        elif kind != "end":
            log.append(msg)
    return log, target


def _stream_page(url: str, value: str, runner=None, auto_redirect=True):
    t0 = time.monotonic()
    head, tail = PAGE.split("{body}")
    yield head.format(value=value) + "<!-- " + " " * 1024 + " -->"
    yield ('<p id="run"><span class="sp"></span> Sedang memproses… jangan tutup halaman ini.</p>'
           '<pre id="lg">')
    target = None
    try:
        for kind, msg in (runner or steps_combined)(url):
            if kind == "found":
                target = msg
                continue
            if kind == "end":
                break
            icon = {"ok": "✔", "warn": "⚠", "error": "✖"}.get(kind, "•")
            yield f"[{time.monotonic() - t0:5.1f}s] {icon} {html.escape(msg)}\n"
    except Exception as err:  # jangan putuskan stream tanpa pesan
        yield f"[{time.monotonic() - t0:5.1f}s] ✖ Error tak terduga: {html.escape(str(err))}\n"
    yield "</pre>"
    if target:
        safe = html.escape(target, quote=True)
        if auto_redirect:
            yield (f'<p id="st" class="ok">Ditemukan! Mengalihkan ke <a href="{safe}">{safe}</a>…</p>'
                   f'<script>document.getElementById("run").style.display="none";'
                   f'location.replace({json.dumps(target).replace("</", "<\\/")});</script>'
                   f'<noscript><meta http-equiv="refresh" content="0;url={safe}"></noscript>')
        else:
            yield (f'<script>document.getElementById("run").style.display="none";</script>'
                   f'<p id="st" class="ok">Selesai! Link tujuan: <a href="{safe}" target="_blank" rel="noopener">{safe}</a></p>')
    else:
        yield ('<script>document.getElementById("run").style.display="none"</script>')
        yield (f'<p id="st" class="err">Selesai ({time.monotonic() - t0:.1f} detik): '
               f'link ez4short tidak ditemukan.</p>')
    yield "</body></html>"


PAGE = """<!doctype html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>getlink</title>
<style>body{{font-family:system-ui,sans-serif;max-width:820px;margin:2rem auto;padding:0 1rem}}
pre{{background:#111;color:#ddd;padding:1rem;border-radius:8px;overflow:auto;white-space:pre-wrap;word-break:break-all}}
input[type=text]{{width:75%;padding:.5rem}}
.sp{{display:inline-block;width:1em;height:1em;border:2px solid #888;border-top-color:transparent;border-radius:50%;animation:r 1s linear infinite;vertical-align:-2px}}
@keyframes r{{to{{transform:rotate(360deg)}}}}.ok{{color:#16a34a}}.err{{color:#dc2626}}</style></head><body>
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
    if "text/html" in request.headers.get("Accept", ""):
        # Browser: stream log langsung agar user tahu progresnya.
        resp = Response(stream_with_context(_stream_page(url, value)), mimetype="text/html")
        resp.headers["X-Accel-Buffering"] = "no"
        resp.headers["Cache-Control"] = "no-store"
        return resp
    # Klien non-browser (curl, dll): perilaku klasik, 302 jika ketemu.
    try:
        log, target = resolve(url)
    except Exception as err:
        return Response(PAGE.format(value=value, body=f"<pre>{html.escape(str(err))}</pre>"),
                        status=502, mimetype="text/html")
    if target:
        return redirect(target, code=302)
    lines = "\n".join(html.escape(x) for x in log)
    body = f"<p>Tidak ditemukan link ez4short setelah {MAX_ATTEMPTS} percobaan.</p><pre>{lines}</pre>"
    return PAGE.format(value=value, body=body)


BOOKMARKLET = ("javascript:(function(){location.href='https://getlink.naufix.space/?url='"
               "+encodeURIComponent(location.href);})();")




@app.get("/ez4short")
def ez4short_page():
    url = (request.args.get("url") or "").strip()
    if not url:
        return PAGE.format(value="", body="<p>Masukkan URL <code>ez4short.com</code> pada parameter <code>?url=</code>.</p>")
    value = html.escape(url, quote=True)
    if not allowed(url):
        body = "<p>URL tidak valid atau menuju alamat internal.</p>"
        return Response(PAGE.format(value=value, body=body), status=400, mimetype="text/html")
    if not BROWSER_URL:
        return Response(PAGE.format(value=value, body="<p>Browser service belum dikonfigurasi.</p>"), status=503, mimetype="text/html")
    resp = Response(stream_with_context(_stream_page(url, value, runner=solve_browser, auto_redirect=False)), mimetype="text/html")
    resp.headers["X-Accel-Buffering"] = "no"
    resp.headers["Cache-Control"] = "no-store"
    return resp

@app.get("/bookmarklet")
def bookmarklet():
    body = (f'<p>Seret tombol ini ke bookmark bar:</p><p><a href="{html.escape(BOOKMARKLET, quote=True)}" '
            'style="padding:.5rem 1rem;background:#2563eb;color:#fff;border-radius:6px;text-decoration:none">'
            'getlink</a></p><p>Lalu klik di halaman yang ingin diproses.</p>'
            f'<pre>{html.escape(BOOKMARKLET)}</pre>')
    return PAGE.format(value="", body=body)


if __name__ == "__main__":
    app.run("127.0.0.1", 8095)
