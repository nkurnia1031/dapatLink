import pytest

import app as appmod


@pytest.fixture
def client():
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client()


@pytest.mark.parametrize("url", [
    "https://ez4short.com/abc", "http://ez4short.com/", "https://sub.ez4short.com/x",
    "https://droplink.co/iND2Hj", "http://droplink.co/", "https://sub.droplink.co/x",
])
def test_is_ez4short_true(url):
    assert appmod.is_ez4short(url)


@pytest.mark.parametrize("url", [
    "https://notez4short.com/x", "https://ez4short.com.evil.io/x", "https://example.com/?u=ez4short.com",
    "https://notdroplink.co/x", "https://droplink.co.evil.io/x",
])
def test_is_ez4short_false(url):
    assert not appmod.is_ez4short(url)


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://127.1.2.3:80/", "http://localhost/", "http://10.0.0.5/",
    "http://192.168.1.1/", "http://172.16.0.1/", "http://169.254.169.254/latest/meta-data",
    "http://[::1]/", "http://0.0.0.0/", "http://printer.local/", "http://intranet/",
    "ftp://example.com/", "file:///etc/passwd", "http://example.com:8081/",
    "http://user:pw@example.com/", "http://[::ffff:127.0.0.1]/", "http://2130706433/",
])
def test_internal_or_invalid_rejected(url):
    assert not appmod.allowed(url)


def test_external_ip_allowed():
    assert appmod.allowed("https://8.8.8.8/x")
    assert appmod.allowed("http://1.1.1.1:80/x")


def test_external_host_allowed(monkeypatch):
    monkeypatch.setattr(appmod.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    assert appmod.allowed("https://vuotlink.im/abc")
    assert appmod.allowed("https://example.org/abc")


def test_host_resolving_to_internal_rejected(monkeypatch):
    monkeypatch.setattr(appmod.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("127.0.0.1", 0))])
    assert not appmod.allowed("https://evil.example.com/")


def test_unresolvable_rejected(monkeypatch):
    def boom(*a, **k):
        raise OSError("nope")
    monkeypatch.setattr(appmod.socket, "getaddrinfo", boom)
    assert not appmod.allowed("https://does-not-exist.example/")


def test_extract_alias():
    assert appmod.extract_alias("https://vuotlink.im/abc") == "abc"
    assert appmod.extract_alias("https://x.y/go?code=zzz") == "zzz"


def test_home_ok(client):
    assert client.get("/").status_code == 200


def test_internal_url_returns_400(client):
    assert client.get("/?url=http://127.0.0.1:8081").status_code == 400


def test_redirect_on_ez4short(client, monkeypatch):
    monkeypatch.setattr(appmod, "resolve", lambda u: (["x"], "https://ez4short.com/abc"))
    monkeypatch.setattr(appmod, "allowed", lambda u: True)
    r = client.get("/?url=https://vuotlink.im/abc")
    assert r.status_code == 302 and r.headers["Location"] == "https://ez4short.com/abc"


def test_log_shown_and_escaped_without_target(client, monkeypatch):
    monkeypatch.setattr(appmod, "resolve", lambda u: (["[1/10] <script>x</script>"], None))
    monkeypatch.setattr(appmod, "allowed", lambda u: True)
    r = client.get("/?url=https://vuotlink.im/abc")
    assert r.status_code == 200 and b"<script>x</script>" not in r.data and b"&lt;script&gt;" in r.data


def test_bookmarklet_page(client):
    r = client.get("/bookmarklet")
    assert r.status_code == 200 and b"encodeURIComponent(location.href)" in r.data


def _fake_steps(events):
    def gen(url):
        yield from events
    return gen


HTML = {"Accept": "text/html,application/xhtml+xml"}


def test_stream_shows_progress_and_redirects_via_js(client, monkeypatch):
    monkeypatch.setattr(appmod, "allowed", lambda u: True)
    monkeypatch.setattr(appmod, "steps_combined", _fake_steps([
        ("info", "Percobaan 1/10: mengirim permintaan…"), ("warn", "Percobaan 1/10: gagal"),
        ("ok", "Target ez4short ditemukan: https://ez4short.com/abc"),
        ("found", "https://ez4short.com/abc"), ("end", None)]))
    r = client.get("/?url=https://vuotlink.im/abc", headers=HTML)
    body = r.get_data(as_text=True)
    assert r.status_code == 200 and r.headers["X-Accel-Buffering"] == "no"
    assert "Percobaan 1/10: mengirim permintaan" in body and "Sedang memproses" in body
    assert 'location.replace("https://ez4short.com/abc")' in body


def test_stream_not_found_message(client, monkeypatch):
    monkeypatch.setattr(appmod, "allowed", lambda u: True)
    monkeypatch.setattr(appmod, "steps_combined", _fake_steps([("warn", "<b>x</b>"), ("end", None)]))
    body = client.get("/?url=https://vuotlink.im/abc", headers=HTML).get_data(as_text=True)
    assert "tidak ditemukan" in body and "<b>x</b>" not in body and "&lt;b&gt;x&lt;/b&gt;" in body
    assert "location.replace" not in body


def test_stream_unexpected_error_reported(client, monkeypatch):
    def boom(url):
        yield "info", "mulai"
        raise RuntimeError("meledak")
    monkeypatch.setattr(appmod, "allowed", lambda u: True)
    monkeypatch.setattr(appmod, "steps_combined", boom)
    body = client.get("/?url=https://vuotlink.im/abc", headers=HTML).get_data(as_text=True)
    assert "meledak" in body and "tidak ditemukan" in body


def test_curl_style_client_gets_302(client, monkeypatch):
    monkeypatch.setattr(appmod, "allowed", lambda u: True)
    monkeypatch.setattr(appmod, "steps_combined", _fake_steps([("found", "https://ez4short.com/abc"), ("end", None)]))
    r = client.get("/?url=https://vuotlink.im/abc", headers={"Accept": "*/*"})
    assert r.status_code == 302 and r.headers["Location"] == "https://ez4short.com/abc"


def test_ez4short_direct_uses_browser(client, monkeypatch):
    monkeypatch.setattr(appmod, "allowed", lambda u: True)
    monkeypatch.setattr(appmod, "BROWSER_URL", "http://127.0.0.1:8200")
    monkeypatch.setattr(appmod, "solve_browser", lambda u: iter([
        ("info", "Membuka di browser"),
        ("found", "https://tujuan-akhir.example/file"),
    ]))
    r = client.get("/ez4short?url=https://ez4short.com/zPOs", headers=HTML)
    body = r.get_data(as_text=True)
    assert r.status_code == 200
    assert "Membuka di browser" in body
    assert "https://tujuan-akhir.example/file" in body and "location.replace" not in body


def test_combined_runs_stage2_when_healthy(monkeypatch):
    monkeypatch.setattr(appmod, "steps", _fake_steps([("found", "https://ez4short.com/x"), ("end", None)]))
    monkeypatch.setattr(appmod, "browser_healthy", lambda: True)
    monkeypatch.setattr(appmod, "solve_browser", lambda u: iter([("ok", "ok"), ("found", "https://note3s.top/notes/ABC")]))
    events = list(appmod.steps_combined("https://vuotlink.im/a"))
    assert ("found", "https://note3s.top/notes/ABC") in events


def test_combined_skips_stage2_when_unhealthy(monkeypatch):
    monkeypatch.setattr(appmod, "steps", _fake_steps([("found", "https://ez4short.com/x"), ("end", None)]))
    monkeypatch.setattr(appmod, "browser_healthy", lambda: False)
    events = list(appmod.steps_combined("https://vuotlink.im/a"))
    assert ("found", "https://ez4short.com/x") in events


def test_combined_direct_stage2_url_skips_stage1(monkeypatch):
    def fail_stage1(_url):
        raise AssertionError("Stage 1 should be skipped for direct stage 2 URL")

    monkeypatch.setattr(appmod, "steps", fail_stage1)
    monkeypatch.setattr(appmod, "browser_healthy", lambda: True)
    monkeypatch.setattr(appmod, "solve_browser", lambda u: iter([("ok", "ok"), ("found", "https://cdn.aaceimg.com/4291.mp4")]))
    events = list(appmod.steps_combined("https://droplink.co/iND2Hj"))
    assert ("found", "https://cdn.aaceimg.com/4291.mp4") in events
