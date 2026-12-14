import asyncio
import json
import os
import queue
import threading
from flask import Flask, Response, request
from playwright.async_api import async_playwright

app = Flask(__name__)
TOKEN = os.environ.get("BROWSER_TOKEN", "")
BRAVE_PATH = "/usr/bin/brave-browser"
MAX_CONCURRENT = int(os.environ.get("MAX_CONCURRENT", "2"))
BROWSER_SEM = threading.Semaphore(MAX_CONCURRENT)


async def _solve_async(start_url: str, emit):
    launch_opts = {
        "headless": True,
        "proxy": {"server": "socks5://127.0.0.1:9050"},
        "args": ["--no-sandbox", "--disable-dev-shm-usage"],
    }
    if os.path.exists(BRAVE_PATH):
        launch_opts["executable_path"] = BRAVE_PATH
        emit("info", "Menggunakan Brave Browser (adblocker aktif)…")

    async with async_playwright() as p:
        b = await p.chromium.launch(**launch_opts)
        try:
            ctx = await b.new_context(viewport={"width": 1280, "height": 800})
            page = await ctx.new_page()
            emit("info", f"Membuka {start_url} di browser (Tor)…")
            await page.goto(start_url, wait_until="domcontentloaded", timeout=60000)

            for step in range(1, 7):
                try:
                    await page.wait_for_selector(
                        ".submitBtn, #go_d2, #finalDestinationControl",
                        state="attached",
                        timeout=45000,
                    )
                except Exception:
                    emit("warn", f"Tahap {step}: elemen target tidak ditemukan di {page.url}")
                    break

                await asyncio.sleep(1.5)
                emit("info", f"Tahap {step}: {page.url}")

                if await page.locator("#finalDestinationControl").count() > 0:
                    emit("ok", "Klik #finalDestinationControl via JS…")
                    prev_url = page.url
                    await page.evaluate(
                        "() => { const el = document.querySelector('#finalDestinationControl'); if (el) el.click(); }"
                    )
                    for _ in range(20):
                        if page.url != prev_url:
                            break
                        await asyncio.sleep(0.5)
                    emit("info", f"Tahap 4: {page.url}, menunggu tombol .get-link…")
                    try:
                        await page.wait_for_selector(".get-link", state="attached", timeout=30000)
                        emit("info", "Menunggu countdown tombol .get-link selesai…")
                        href = ""
                        for _ in range(25):
                            href = await page.evaluate("""() => {
                                const el = document.querySelector('.btn.btn-success.btn-lg.get-link') || document.querySelector('.get-link');
                                if (!el) return '';
                                const raw = (el.getAttribute('href') || '').trim();
                                if (!raw || raw === '#' || raw.toLowerCase().startsWith('javascript:')) return '';
                                return el.href || raw;
                            }""")
                            if href and href.startswith("http") and "ez4short.com" not in href and "droplink.co" not in href:
                                emit("ok", f"Link tujuan ditemukan dari href: {href}")
                                emit("found", href)
                                return
                            await asyncio.sleep(1)
                        emit("ok", "Klik .get-link via JS…")
                        before_pages = len(ctx.pages)
                        url_before = page.url
                        await page.evaluate("""() => {
                            const el = document.querySelector('.btn.btn-success.btn-lg.get-link') || document.querySelector('.get-link');
                            if (el) el.click();
                        }""")
                        for _ in range(20):
                            if len(ctx.pages) > before_pages:
                                await asyncio.sleep(2)
                                emit("found", ctx.pages[-1].url)
                                return
                            if page.url != url_before:
                                emit("found", page.url)
                                return
                            await asyncio.sleep(0.5)
                    except Exception as exc:
                        emit("warn", f"Tahap 4 gagal: {exc}")
                    emit("found", page.url)
                    return

                # Langsung klik #go_d2 (jika ada) atau semua .submitBtn via JS tanpa menunggu iklan
                prev_url = page.url
                clicked_id = await page.evaluate("""() => {
                    const go = document.getElementById('go_d2');
                    if (go) { go.click(); return 'go_d2'; }
                    const btns = [...document.querySelectorAll('.submitBtn')];
                    btns.forEach(b => b.click());
                    return btns.map(b => b.id || 'submitBtn').join(',') || 'none';
                }""")
                emit("ok", f"Klik {clicked_id} via JS, menunggu halaman berikutnya…")
                for _ in range(24):
                    if page.url != prev_url:
                        break
                    await asyncio.sleep(0.5)
                await asyncio.sleep(1.5)
        finally:
            await b.close()


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/solve")
def solve():
    if TOKEN and request.headers.get("Authorization") != f"Bearer {TOKEN}":
        return {"error": "unauthorized"}, 401
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return {"error": "url required"}, 400

    def generate():
        q = queue.Queue()

        def q_emit(kind, msg):
            q.put((kind, msg))

        def runner():
            acquired = BROWSER_SEM.acquire(blocking=False)
            if not acquired:
                q_emit("info", f"Antrean penuh (maks {MAX_CONCURRENT} proses browser bersamaan). Menunggu giliran…")
                BROWSER_SEM.acquire()
                q_emit("ok", "Giliran didapat, memulai browser…")
            try:
                asyncio.run(_solve_async(url, q_emit))
            except Exception as exc:
                q.put(("error", f"Browser error: {exc}"))
            finally:
                BROWSER_SEM.release()
                q.put(("end", None))

        threading.Thread(target=runner, daemon=True).start()
        while True:
            kind, msg = q.get()
            yield json.dumps({"kind": kind, "msg": msg}) + "\n"
            if kind == "end":
                break

    return Response(generate(), mimetype="application/x-ndjson")
