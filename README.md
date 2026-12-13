# dapatLink

Web kecil (Flask) untuk menelusuri short-link `vuotlink.im`.

    https://getlink.naufix.space/?url=https://vuotlink.im/<alias>

- Maksimal 10 percobaan; semua hasil ditampilkan sebagai HTML.
- Jika ditemukan URL ber-host `ez4short.com` / `*.ez4short.com`, langsung redirect (302).
- Semua host eksternal diizinkan; alamat internal (localhost, IP privat/link-local, port selain 80/443, `.local`, dst) diblok, termasuk di tiap redirect.
- Redirect hanya ke ez4short. Service dijalankan lewat `torsocks`.
- Bookmarklet: buka `/bookmarklet` lalu seret tombolnya ke bookmark bar (isi di `bookmarklet.js`).
- Jembatan Tor (`deploy/tor-docker-bridge-conn`): memilih container `bot-tts-*` dengan Tor aktif (circuit established), acak + failover.
- Halaman browser menampilkan log proses secara langsung (streaming); klien non-browser (curl) tetap mendapat 302.
- CI/CD: `.github/workflows/ci-cd.yml` (test pytest -> deploy SSH ke worker1 pada push ke `main`).

## Jalankan

    python3 -m venv venv && . venv/bin/activate && pip install -r requirements.txt
    gunicorn -b 127.0.0.1:8095 --timeout 400 app:app
