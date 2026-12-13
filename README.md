# SpeicherWerk · Battery Storage Dispatch & SaaS Platform

Live Demo: **https://speicherwerk.devdivo.my.id** (Fallback Vercel: `https://speicherwerk.vercel.app`) · API: `https://speicherwerk-production.up.railway.app`

SpeicherWerk membandingkan penjadwalan baterai (MILP SciPy HiGHS, rule-based, dan idle baseline) menggunakan harga sintetis, CSV privat terisolasi PostgreSQL RLS, serta data pasar listrik Jerman resmi **SMARD.de (`DE-LU` · Bundesnetzagentur CC BY 4.0)**. Hasil adalah simulasi historis/ex-post tanpa biaya jaringan maupun kontrol perangkat fisik (telemetri bersifat *read-only* termasuk ingest `ESP32 + INA226` & emulator protokol).

## Status Terkini (13 Desember 2026)

- **Stack Produksi Live ($0 Tier):** Next.js + Apache ECharts di **Vercel Hobby**, **Cloudflare Free Proxy + SSL `Full (strict)` + Bot Fight Mode + WAF Rate Limit**, FastAPI + Embedded Worker di **Railway**, PostgreSQL 16 + RLS non-superuser (`sw_m3_runtime`) di **Neon Frankfurt**, **OIDC Auth0** + federated logout (`/workspace`), serta **Grafana Cloud Free (`EU Germany`)** via OTLP push.
- **Fitur Utama:** Perbandingan skenario `10%` vs `30%` (`€2,75` vs `€2,20`, selisih `−€0,55`), kalender Berlin DST (`92/96/100` interval), UI penuh `DE | EN`, impor CSV dengan pratinjau error per baris, impor langsung **SMARD DE-LU**, backtest 1–31 hari (`AT-12`), ekspor CSV/PDF dengan guard lisensi, serta kontrak ingest telemetri `POST /v1/devices/telemetry`.
- **Verifikasi:** `63` tes Python (`coverage 84%`), `ruff`, `mypy`, `10/10` Playwright + Axe WCAG 2.1 AA, benchmark emulator ESP32+INA226 (`200/200` sukses, `352,1 req/s`), dan **GitHub Actions `Core checks` hijau**.
- **Catatan Transparansi:** Belum ada koneksi ke perangkat fisik komersial, langganan/billing, maupun pengiriman email otomatis; backup terjadwal diuji di lokal sedangkan alert Grafana siap ditambahkan contact point email di panel Grafana.

## Menjalankan di komputer Divo

Database sintetis terpisah menggunakan PostgreSQL 16 di 127.0.0.1:55432. Bila belum aktif, jalankan:

    & 'C:\Program Files\PostgreSQL\16\bin\pg_ctl.exe' -D 'C:\Users\MAS DIVO\Documents\Codex\2026-12-13\oke\work\speicherwerk-pg' -l 'C:\Users\MAS DIVO\Documents\Codex\2026-12-13\oke\work\speicherwerk-postgres.log' -o '-h 127.0.0.1 -p 55432' -w start

Dari folder proyek, siapkan dependensi dan skema. Role bootstrap berikut untuk database lokal pengembangan saja:

    python -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
    .\.venv\Scripts\python.exe -m pip install -e . --no-deps
    .\.venv\Scripts\alembic.exe upgrade head
    & 'C:\Program Files\PostgreSQL\16\bin\psql.exe' -h 127.0.0.1 -p 55432 -U swlocal -d postgres -v ON_ERROR_STOP=1 -f ops/bootstrap-local-rls.sql
    cd web
    npm ci
    npm run build

Jalankan empat terminal terpisah; tiga pertama dari folder proyek dan yang terakhir dari web:

    .\.venv\Scripts\python.exe -m uvicorn speicherwerk.simulator_service:app --host 127.0.0.1 --port 8010
    .\.venv\Scripts\python.exe -m uvicorn speicherwerk.local:app --host 127.0.0.1 --port 8008
    .\.venv\Scripts\python.exe -m speicherwerk.worker
    npm run start

Buka http://127.0.0.1:3000. Berhentinya proses lokal atau restart komputer mematikan layanan. Untuk pengujian integrasi, gunakan database uji terisolasi dan jangan menjalankan worker tambahan pada database yang sama saat pytest menguji antrean.

## Bukti pengujian

- 46 tes Python lulus pada Windows, termasuk pemeriksaan role database non-superuser dan login OIDC dengan issuer HTTPS uji. Dua peringatan deprecation dependensi masih ada.
- 8 tes Playwright Chromium lulus pada staging lokal, termasuk alur impor, optimasi dan PDF, serta pemeriksaan otomatis axe dan overflow pada 320, 390, 768 dan 1440 px. Ini bukan audit aksesibilitas penuh.
- Ruff, mypy, build Python dan build Next.js lulus secara lokal. Coverage gabungan pernyataan dan cabang 83% pada pengukuran 45 tes, sebelum satu tes keamanan tambahan.
- Uji baca /v1/catalog selama 10 menit dengan 10 klien, data sintetis 10 workspace/100 aset/365 hari, menghasilkan 5.989 sukses dari 5.990 permintaan; p50 28,01 ms dan p95 68,74 ms. Satu ReadError belum terjelaskan. Pengukuran mencakup menit awal tanpa pemanasan terpisah, sehingga bukan pembuktian penuh protokol target. Data mentah ada di folder work di luar source.
- 100 optimasi satu hari sintetis pada satu proses berhasil, p50 24,59 ms dan p95 37,51 ms. Mesin Intel i5-14400F, RAM 17.013.862.400 byte, Windows, Python 3.11.16 dan SciPy 1.17.1. Angka hanya berlaku pada kondisi uji lokal.
- Latihan dump terenkripsi dan restore ke database baru mencocokkan jumlah dan hash isi 17 tabel. Kunci acak dibuang setelah latihan; file latihan tidak dapat dipakai sebagai cadangan produksi.
- Prometheus dan Grafana berjalan lokal, datasource dan empat panel terpasang; aturan alarm diperiksa dengan promtool. Penerima notifikasi belum dikonfigurasi.

Pengujian dapat diulang dengan python -m pytest, ruff check src tests migrations ops, ruff format --check src tests migrations ops, mypy src, dan dari web npm run build serta npm run test:e2e setelah menyiapkan layanan dan sesi sintetis dalam database uji sw_ dengan ops/seed_e2e.py. Skrip sesi ini khusus database lokal sintetis dan bukan mekanisme login pengguna.

## Contoh perhitungan

Dengan kapasitas 100 kWh, energi awal 50 kWh, harga 150 lalu 30 EUR/MWh dan biaya degradasi 10 EUR/MWh, skenario cadangan 10% menghasilkan margin simulasi €2,75; cadangan 30% menghasilkan €2,20; selisih B − A adalah −€0,55. Biaya jaringan, pajak, modal dan biaya pasar tidak termasuk. Lihat tests/test_engine.py untuk kasus acuan dan ops/ untuk skrip pengujian operasional sintetis.
