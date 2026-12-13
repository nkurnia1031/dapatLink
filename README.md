# dapatLink

Web kecil (Flask) untuk menelusuri short-link `vuotlink.im`.

    https://getlink.naufix.space/?url=https://vuotlink.im/<alias>

- Maksimal 10 percobaan; semua hasil ditampilkan sebagai HTML.
- Jika ditemukan URL ber-host `ez4short.com` / `*.ez4short.com`, langsung redirect (302).
- Input dibatasi ke host `vuotlink.im` (mencegah SSRF); redirect hanya ke ez4short.

## Jalankan

    python3 -m venv venv && . venv/bin/activate && pip install -r requirements.txt
    gunicorn -b 127.0.0.1:8095 --timeout 400 app:app
