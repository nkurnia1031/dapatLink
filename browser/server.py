import asyncio
import json
import os
import queue
import threading
from flask import Flask, Response, request
from playwright.async_api import async_playwright

app = Flask(__name__)
TOKEN = os.environ.get("BROWSER_TOKEN", "")


async def _do_ad_step(ctx, page, selector, emit):
    loc = page.locator(selector)
    if await loc.count() == 0 or not await loc.first.is_visible():
        return False
    before = len(ctx.pages)
    await page.evaluate(f"() => {{ const el = document.querySelector({json.dumps(selector)}); if (el) el.click(); }}")
    emit("info", f"Klik {selector}, menunggu tab iklan…")
    for _ in range(16):
        if len(ctx.pages) > before:
            break
        await asyncio.sleep(0.5)
    if len(ctx.pages) > before:
        ad_page = ctx.pages[-1]
        await ad_page.bring_to_front()
        emit("info", "Tab iklan aktif, menunggu 11 detik…")
        await asyncio.sleep(11)
        try:
            await ad_page.close()
        except Exception:
            pass
    else:
        emit("info", "Menunggu 11 detik…")
        await asyncio.sleep(11)
    await page.bring_to_front()
    await asyncio.sleep(1)
    return True


async def _solve_async(start_url: str, emit):
    async with async_playwright() as p:
        b = await p.chromium.launch(
            headless=True,
            proxy={"server": "socks5://127.0.0.1:9050"},
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        try:
            ctx = await b.new_context(viewport={"width": 1280, "height": 800})
            page = await ctx.new_page()
            emit("info", f"Membuka {start_url} di browser (Tor)…")
            await page.goto(start_url, wait_until="domcontentloaded", timeout=60000)

            for step in range(1, 7):
                try:
                    await page.wait_for_selector(
                        ".submitBtn, #stepOne, #finalDestinationControl",
                        state="attached",
                        timeout=45000,
                    )
                except Exception:
                    emit("warn", f"Tahap {step}: elemen target tidak ditemukan di {page.url}")
                    break

                await asyncio.sleep(2)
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
                        await asyncio.sleep(3)
                        before_pages = len(ctx.pages)
                        url_before_get = page.url
                        res = await page.evaluate("""() => {
                            const el = document.querySelector('.btn.btn-success.btn-lg.get-link') || document.querySelector('.get-link');
                            if (!el) return null;
                            const href = el.getAttribute('href') || '';
                            el.click();
                            return href;
                        }""")
                        emit("ok", f"Klik .get-link via JS (href={res or '-'})…")
                        for _ in range(20):
                            if len(ctx.pages) > before_pages:
                                await asyncio.sleep(2)
                                emit("found", ctx.pages[-1].url)
                                return
                            if page.url != url_before_get:
                                emit("found", page.url)
                                return
                            await asyncio.sleep(0.5)
                        if res and res.startswith("http"):
                            emit("found", res)
                            return
                    except Exception as exc:
                        emit("warn", f"Tahap 4 gagal: {exc}")
                    emit("found", page.url)
                    return

                await _do_ad_step(ctx, page, "#stepOne", emit)
                await _do_ad_step(ctx, page, "#stepTwo", emit)

                # Tutup modal jika ada, lalu klik .submitBtn yang visible atau via JS
                clicked = False
                for _ in range(15):
                    res = await page.evaluate("""() => {
                        const mx = document.getElementById('t_modal_close_x');
                        if (mx) mx.click();
                        const btns = [...document.querySelectorAll('.submitBtn')];
                        const vis = btns.find(b => getComputedStyle(b).display !== 'none' && !b.disabled);
                        if (vis) { vis.click(); return vis.id || 'visible'; }
                        return null;
                    }""")
                    if res:
                        emit("ok", f"Klik .submitBtn ({res}) via JS, menunggu halaman berikutnya…")
                        clicked = True
                        break
                    await asyncio.sleep(1)

                if not clicked:
                    emit("warn", "Tombol .submitBtn belum aktif, mencoba klik langsung via JS…")
                    await page.evaluate(
                        "() => { const el = document.querySelector('.submitBtn'); if (el) el.click(); }"
                    )
                await asyncio.sleep(4)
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
            try:
                asyncio.run(_solve_async(url, q_emit))
            except Exception as exc:
                q.put(("error", f"Browser error: {exc}"))
            finally:
                q.put(("end", None))

        threading.Thread(target=runner, daemon=True).start()
        while True:
            kind, msg = q.get()
            yield json.dumps({"kind": kind, "msg": msg}) + "\n"
            if kind == "end":
                break

    return Response(generate(), mimetype="application/x-ndjson")
