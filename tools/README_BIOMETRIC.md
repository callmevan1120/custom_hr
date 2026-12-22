# Integrasi Mesin Absensi Fingerspot Vivo (ISAPI) ke HRMS

Integrasi ini mendukung **Push realtime** langsung dari mesin ke Frappe Cloud dan **Pull susulan** dari PC LAN memakai 1 endpoint idempoten yang sama (anti-duplikat).

## 1. Mapping Karyawan (Wajib)

Di HRMS, buka master **Employee** lalu isi field **Attendance Device ID** agar sama persis dengan *Employee No* pada mesin absensi.

Untuk menarik daftar user dari mesin ke CSV:

```powershell
python tools/hikvision_sync.py --export-users tools/device_users.csv
```

## 2. Aktifkan Push Realtime (Langsung dari Mesin ke Frappe Cloud)

1. Buat token rahasia acak (mis. 32 karakter hex) lalu tambahkan di **Frappe Cloud -> Site Config**:
   ```json
   {
     "biometric_webhook_token": "GANTI_TOKEN_ACAK_PANJANG"
   }
   ```
2. Buka Web UI mesin: `http://192.168.3.180/doc/index.html` -> **Configuration -> Network -> Advanced Settings -> HTTP Listening** (atau menu *Platform Access / HTTP Host*):
   - **Protocol**: `HTTPS`
   - **Addressing Format**: `hostname`
   - **Host Name**: `<site-kamu>.frappe.cloud`
   - **Port**: `443`
   - **URL**: `/api/method/custom_hr.api.biometric.push?token=GANTI_TOKEN_ACAK_PANJANG`
   - **Authentication**: `none` (autentikasi sudah dijaga oleh `biometric_webhook_token`; pastikan total panjang URL <= 128 karakter)
   - Pastikan **DNS** mesin aktif (`8.8.8.8`) dan mesin memiliki akses internet keluar.

## 3. Pasang Script Pull di PC Kantor (Jaga-jaga Jika Internet Sempat Putus)

1. Salin `tools/hikvision_sync.example.json` menjadi `tools/hikvision_sync.json` lalu isi URL mesin, password mesin, URL Frappe Cloud, serta API Key & Secret user ber-role **HR User / HR Manager**.
2. Uji tarik data tanpa menulis ke HRMS:
   ```powershell
   python tools/hikvision_sync.py --dry-run
   ```
3. Jalankan 1x sinkronisasi:
   ```powershell
   python tools/hikvision_sync.py
   ```
4. Untuk penarikan susulan tanggal tertentu:
   ```powershell
   python tools/hikvision_sync.py --since 2026-12-16T00:00:00+07:00
   ```
5. Jadwalkan di **Windows Task Scheduler** tiap 5–15 menit (atau 1 menit jika tidak memakai Push):
   - Program: `python.exe`
   - Arguments: `C:\path\to\tools\hikvision_sync.py --config C:\path\to\tools\hikvision_sync.json`

## Aturan Otomatis di HRMS

- **Filter event:** hanya menerima verifikasi berhasil (`minor` `75` wajah, `38` sidik jari, `1` kartu). Event orang lewat (`104`), gagal (`76`/`39`), dan kunci pintu (`21`/`22`) otomatis diabaikan.
- **Anti-duplikat:** Push dan Pull memakai ID event kanonik yang sama (`hik:<mac>#<serialNo>`) dan memeriksa timestamp karyawan.
- **Auto `IN` / `OUT`:** scan pertama hari itu = `IN`; scan ulang dalam < 10 menit diabaikan (anti scan ganda); scan berikutnya >= 10 menit = `OUT`.
- **Anti Early Exit palsu:** `OUT` dari mesin sebelum jam selesai shift tidak langsung mengunci `Attendance`, sehingga jika karyawan scan lagi saat jam pulang sebenarnya, sistem memakai jam pulang terakhir (`First Check-in and Last Check-out`).
