import asyncio
import json
import os
import time
from flask import Flask, Response, request
from playwright.async_api import async_playwright

app = Flask(__name__)
TOKEN = os.environ.get("BROWSER_TOKEN", "")


async def _click_visible(page, selector):
    loc = page.locator(selector)
    for i in range(await loc.count()):
        el = loc.nth(i)
        if await el.is_visible() and await el.is_enabled():
            await el.click()
            return True
    return False


async def _do_ad_step(ctx, page, selector, emit):
    before = len(ctx.pages)
    if not await _click_visible(page, selector):
        return False
    emit("info", f"Klik {selector}, menunggu tab iklan…")
    for _ in range(15):
        if len(ctx.pages) > before:
            break
        await asyncio.sleep(0.5)
    if len(ctx.pages) > before:
        ad_page = ctx.pages[-1]
        await ad_page.bring_to_front()
        emit("info", "Tab iklan aktif, menunggu 10 detik…")
        await asyncio.sleep(10)
        try:
            await ad_page.close()
        except Exception:
            pass
    else:
        emit("info", "Menunggu 10 detik…")
        await asyncio.sleep(10)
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
                    emit("info", "Tombol akhir #finalDestinationControl ditemukan, menunggu siap…")
                    clicked = False
                    for _ in range(30):
                        if await _click_visible(page, "#finalDestinationControl"):
                            clicked = True
                            break
                        await asyncio.sleep(1)
                    if clicked:
                        emit("ok", "Klik #finalDestinationControl, menunggu redirect akhir…")
                        await asyncio.sleep(5)
                        emit("found", page.url)
                        return
                    emit("error", "#finalDestinationControl tidak kunjung aktif")
                    break

                await _do_ad_step(ctx, page, "#stepOne", emit)
                await _do_ad_step(ctx, page, "#stepTwo", emit)

                clicked = False
                for _ in range(25):
                    if await _click_visible(page, ".submitBtn"):
                        emit("ok", "Klik .submitBtn, menunggu halaman berikutnya…")
                        clicked = True
                        break
                    await asyncio.sleep(1)
                if not clicked:
                    emit("warn", "Tombol .submitBtn tidak muncul setelah menunggu")
                    break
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
        events = []

        def emit(kind, msg):
            events.append((kind, msg))

        # Jalankan async solver dan flush per event tidak bisa langsung dari thread lain tanpa queue,
        # jadi kita pakai queue sederhana atau jalankan sinkron per step.
        # Untuk kesederhanaan, kita pakai queue.Queue + thread.
        import queue, threading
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
