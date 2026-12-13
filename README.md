# SIA JPM

API akuntansi dengan penyimpanan MySQL di database `jawa_pratama`.
Kode dipisah berdasarkan tanggung jawab supaya alur tiap bagian mudah dipelajari.
Transaksi InnoDB menjaga penomoran, posting jurnal, pembayaran invoice, tutup buku,
dan upload CSV tetap konsisten saat ada request bersamaan.

## Menjalankan

```powershell
python -m pip install -r requirements.txt
$env:MYSQL_HOST = "127.0.0.1"
$env:MYSQL_PORT = "3306"
$env:MYSQL_USER = "root"
$env:MYSQL_DATABASE = "jawa_pratama"
# Atur MYSQL_PASSWORD di environment Windows sesuai password MySQL lokal.
python run_server.py
```

Server berjalan di `http://127.0.0.1:8000`. Database `jawa_pratama` harus sudah
dibuat di phpMyAdmin. Saat server dimulai, tabel-tabel aplikasi dibuat otomatis
di dalam database tersebut; `jawa_pratama` sendiri bukan nama tabel tunggal.
Password tidak disimpan di source code.

Buka `http://127.0.0.1:8000` di Chrome untuk menggunakan dashboard. Frontend
menyediakan formulir jurnal, invoice, penerimaan dan reklasifikasi, biaya vendor,
upload CSV, laporan, pembatalan, serta tutup periode. Asset frontend berada di
folder `web/`; frontend menggunakan endpoint API lokal yang sama.

Untuk tes otomatis, `Ledger(db_path=...)` memakai SQLite sementara sehingga
pengujian tidak menyentuh database MySQL milik pengguna.

Jalankan pengujian:

```powershell
python -m unittest discover -s tests -v
```

## Menyiapkan demo online di Vercel

Vercel menjalankan aplikasi Python ini sebagai fungsi WSGI melalui `app.py`.
File `vercel.json` memastikan halaman, CSS, dan JavaScript di folder `web/`
ikut tersedia untuk aplikasi.

Vercel hanya menjalankan aplikasi; database MySQL harus berada di layanan
database yang bisa menerima koneksi dari Vercel. phpMyAdmin adalah alat untuk
mengelola database, bukan server database yang bisa dipakai sebagai alamat
koneksi. Jangan memakai `localhost` atau database asli `jawa_pratama`.

1. Impor repository GitHub proyek ini ke Vercel.
2. Buat database MySQL demo terpisah pada penyedia database yang mendukung
   koneksi jarak jauh dari Vercel.
3. Tambahkan variabel lingkungan di pengaturan proyek Vercel:
   `MYSQL_HOST`, `MYSQL_PORT`, `MYSQL_USER`, `MYSQL_PASSWORD`, dan
   `MYSQL_DATABASE`. Untuk TiDB Cloud, tambahkan juga `MYSQL_SSL=true`.
   Isi semua nilai dari detail koneksi database demo; jangan simpan password
   di GitHub atau di file kode.
4. Deploy atau redeploy proyek. Saat aplikasi pertama kali memakai database,
   aplikasi membuat tabel dan akun dasar secara otomatis.
5. Buka alamat Vercel dan uji dengan data fiktif.

**Penting:** sesuai pilihan demo terbuka, siapa pun yang menemukan URL dapat
membuka aplikasi dan mengubah data demo. Jangan masukkan data customer atau
rahasia ke demo. Jika ingin membatasi akses hanya untuk manajer, aktifkan login
atau perlindungan akses sebelum membagikan URL. Pengaturan `MYSQL_*` di Vercel
harus menggunakan database demo, bukan database produksi.

## Bentuk request

Semua request JSON memakai UTF-8.

- `POST /api/jurnal`: `{"tanggal":"2026-12-01","keterangan":"Koreksi","baris":[{"akun":"1102","debit":1000,"kredit":0},{"akun":"1201","debit":0,"kredit":1000}]}`
- `GET /api/jurnal?periode=2026-12`
- `POST /api/invoice`: `{"tanggal":"2026-12-01","jatuh_tempo":"2026-12-31","customer":"PT Contoh","baris":[{"tipe":"JASA","jumlah":1000},{"tipe":"TALANGAN","jumlah":200}]}`
- `GET /api/invoice?periode=2026-12` (menampilkan status belum bayar, bayar sebagian, lunas, atau batal)
- `POST /api/penerimaan`: `{"tanggal":"2026-12-10","jumlah":1000,"nomor_invoice":"INV/2026/0001"}` atau ganti nomor invoice dengan `"customer":"PT Contoh"` untuk mengalokasikan ke invoice terbuka dengan jatuh tempo paling awal.
- `POST /api/penerimaan/reklasifikasi`: `{"nomor_penerimaan":"RCV/2026/0001","tanggal":"2026-12-15","customer":"PT Contoh","nomor_invoice":"INV/2026/0001"}`. Jika nomor invoice tidak diberikan, sistem memilih invoice terbuka terlama.
- `POST /api/biaya-vendor`: `{"tanggal":"2026-12-12","vendor":"Pelayaran","jumlah":10000000,"do":[{"do_id":"DO-1","bobot":1},{"do_id":"DO-2","bobot":1}]}`
- `POST /api/mutasi/upload`: `multipart/form-data` dengan field file bernama `file`. Kolom minimum CSV: `Tanggal,Keterangan,Jumlah,Tipe`; format tanggal `DD/MM/YYYY`, jumlah rupiah bulat, tipe `CR` atau `DB`.
- `POST /api/void`: `{"nomor":"INV/2026/0001","tanggal":"2026-12-15"}`. Tanggal opsional (default tanggal server); jurnal asal tidak diubah.
- `POST /api/periode/2026-12/tutup`
- `GET /api/neraca-saldo/2026-12`
- `GET /api/rekonsiliasi/2026-12`

Neraca saldo menampilkan saldo bersih sisi debit/kredit setiap akun untuk
aktivitas jurnal di bulan tersebut, beserta kolom mutasi debit/kredit bruto.
Rekonsiliasi membandingkan mutasi bruto tabel ringkasan dengan detail jurnal.

Semua nominal rupiah berupa integer positif. Jurnal tidak seimbang, periode yang
sudah ditutup, invoice yang sudah dibayar penuh saat dicoba dibayar lagi, dan
pembayaran yang secara eksplisit melebihi sisa invoice ditolak dengan pesan error.
Pembayaran tanpa invoice yang terpilih mengkredit uang muka; baris CSV tanpa
nomor invoice dikreditkan ke uang masuk belum dikenal.

Upload CSV disimpan seluruhnya dalam satu transaksi. Hash konten file dan nomor
baris menjadi kunci idempotensi: upload ulang file identik tidak mencatat lagi,
sedangkan dua transfer identik pada dua baris berbeda tetap tercatat terpisah.
Jika proses berhenti sebelum commit, transaksi dibatalkan dan file dapat diulang.

## Struktur kode

- `sia_jpm/config.py`: membaca host, port, user, password, dan nama database dari environment.
- `sia_jpm/database.py`: koneksi, pembuatan tabel, dan perbedaan dialek MySQL/SQLite.
- `sia_jpm/core.py`: transaksi bersama, validasi jurnal, nomor dokumen, dan saldo ringkasan.
- `sia_jpm/journals.py`, `invoices.py`, `receipts.py`, `vendor_bills.py`: aturan transaksi masing-masing.
- `sia_jpm/bank_import.py`: parsing CSV dan pencegahan upload ganda.
- `sia_jpm/documents.py`: pembatalan melalui jurnal pembalik.
- `sia_jpm/reports.py`: tutup periode, neraca saldo, dan rekonsiliasi.
- `sia_jpm/api.py`: pemetaan endpoint HTTP ke operasi ledger.
- `app.py`: titik masuk WSGI yang dipakai Vercel.
- `vercel.json`: pengaturan Vercel agar file frontend ikut tersedia.
- `web/index.html`, `web/styles.css`, `web/app.js`: halaman dashboard, tampilan, dan interaksi browser.
- `run_server.py`: titik masuk untuk menjalankan server.

## Bagian B: analisis database historis

Database `jpm_historiber` tidak disertakan di folder kerja, sehingga angka dan
kesimpulan empiris Bagian B belum dapat dihitung tanpa mengarang. Setelah database
tersedia, identifikasi nama kolom dan relasi sebenarnya lebih dahulu:

```sql
SELECT name, sql
FROM sqlite_master
WHERE type = 'table'
ORDER BY name;

PRAGMA table_info(customer);
PRAGMA table_info(Delivery_order);
PRAGMA table_info(invoice);
PRAGMA table_info(invoice_baris);
PRAGMA table_info(biaya_DOb);
PRAGMA table_info(penerimaan);
PRAGMA table_info(alokasi_penerimaan);
PRAGMA table_info(mutasi_bank);
```

Nama kolom, kunci relasi invoice-ke-DO, dan identitas baris impor tidak dijelaskan
dalam naskah. Query final untuk piutang, margin per DO, rata-rata waktu pelunasan,
peringkat customer, serta deteksi duplikasi harus disesuaikan dan diuji terhadap
skema itu; hasil akhir disertai SQL yang dijalankan dan rekonsiliasi total.
