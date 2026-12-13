import re
from urllib.parse import parse_qs, unquote, urljoin, urlparse
from bs4 import BeautifulSoup
import requests

# Masukkan URL halaman awal (misal: https://situs-target.com/alias_kamu atau .../go?code=alias_kamu)
page_url = "https://vuotlink.im/nUhk137P"

headers = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": page_url,
}


def extract_alias(raw_url: str) -> str:
    parsed = urlparse(raw_url)
    qs_code = parse_qs(parsed.query).get("code", [None])[0]
    if qs_code:
        return qs_code
    segments = [seg for seg in parsed.path.split("/") if seg]
    return unquote(segments[-1]) if segments else ""


def extract_ad_form_data(html: str) -> str | None:
    soup = BeautifulSoup(html, "html.parser")
    inp = soup.find("input", attrs={"name": "ad_form_data"})
    if inp and inp.get("value"):
        return str(inp["value"])
    return None


def resolve_target_url(raw_url: str, base_url: str) -> str | None:
    raw = raw_url.strip()
    if not raw:
        return None
    parsed = urlparse(urljoin(base_url, raw))
    inner = parse_qs(parsed.query).get("url", [None])[0]
    if inner:
        target = urlparse(urljoin(base_url, inner))
        if target.scheme in ("http", "https"):
            return target.geturl()
    if parsed.hostname == "ez4short.com" or (
        parsed.hostname and parsed.hostname.endswith(".ez4short.com")
    ):
        return parsed.geturl()
    return None


with requests.Session() as session:
    session.headers.update(headers)

    # 1. GET halaman awal untuk mendapatkan cookie & ad_form_data
    get_resp = session.get(page_url, timeout=30)
    get_resp.raise_for_status()

    print("Cookies didapat:", session.cookies.get_dict())

    alias = extract_alias(get_resp.url) or extract_alias(page_url)
    if not alias:
        raise ValueError("Alias tidak ditemukan dari URL.")

    ad_form_data = extract_ad_form_data(get_resp.text)
    origin = f"{urlparse(get_resp.url).scheme}://{urlparse(get_resp.url).netloc}"
    post_url = f"{origin}/links/gosl/?alias={requests.utils.quote(alias, safe='')}"

    # 2. Loop POST maksimal 3 kali seperti pada script JS
    for attempt in range(1, 7):
        payload = {}
        if ad_form_data:
            payload["ad_form_data"] = ad_form_data

        try:
            post_resp = session.post(
                post_url,
                data=payload if payload else "",
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Content-Length": "0" if not payload else str(len(requests.models.RequestEncodingMixin._encode_params(payload))),
                    "X-Requested-With": "XMLHttpRequest",
                    "Accept": "application/json",
                    "Origin": origin,
                    "Referer": get_resp.url,
                },
                timeout=30,
            )
            post_resp.raise_for_status()
            resp_json = post_resp.json()
        except Exception as err:
            print(f"Error request {attempt}: {err}")
            continue

        data = resp_json.get("data") if isinstance(resp_json, dict) and isinstance(resp_json.get("data"), dict) else resp_json
        if not isinstance(data, dict):
            print(f"Request {attempt}: format JSON tidak sesuai.")
            continue

        if data.get("turn_off_get_link") or data.get("is_exhausted"):
            msg = data.get("exhausted_message") or data.get("message") or "Link habis"
            print(f"Exhausted: {msg}")
            break

        raw_target = data.get("url") if isinstance(data.get("url"), str) else ""
        print(f"Request {attempt}: {raw_target or '(URL kosong)'}")

        final_url = resolve_target_url(raw_target, origin)
        if final_url:
            print("Target URL ditemukan:", final_url)
            break

    print("Selesai memeriksa URL.")