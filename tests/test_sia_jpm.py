import os
import ssl
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from unittest.mock import patch

from sia_jpm import APIError, Ledger, SIAApplication
from sia_jpm.config import MySQLConfig
from sia_jpm.database import Database


# Kumpulan tes untuk proses akuntansi dan halaman web.
class MySQLConfigTests(unittest.TestCase):
    def test_mysql_ssl_environment_flag_is_read(self):
        with patch.dict(os.environ, {"MYSQL_SSL": "true"}):
            config = MySQLConfig()

        self.assertTrue(config.ssl)

    def test_mysql_ssl_uses_default_tls_context(self):
        config = MySQLConfig()
        config.ssl = True
        with patch("sia_jpm.database.pymysql.connect") as connect:
            Database("mysql", mysql_config=config).connect()

        self.assertIsInstance(connect.call_args.kwargs["ssl"], ssl.SSLContext)


class LedgerTests(unittest.TestCase):
    # Buat database sementara baru untuk setiap tes.
    def setUp(self):
        handle, self.path = tempfile.mkstemp(suffix=".sqlite3")
        os.close(handle)
        self.ledger = Ledger(self.path)

    def tearDown(self):
        # Hapus database sementara setelah tes selesai.
        for path in (self.path, self.path + "-wal", self.path + "-shm"):
            if os.path.exists(path):
                os.remove(path)

    # Buat invoice contoh yang dipakai oleh beberapa tes.
    def invoice(self, amount=5_000_000):
        return self.ledger.create_invoice(
            {
                "tanggal": "2026-12-01",
                "jatuh_tempo": "2026-12-31",
                "customer": "PT Contoh",
                "baris": [{"tipe": "JASA", "jumlah": amount}],
            }
        )

    # Jurnal yang salah harus ditolak dan tidak boleh mengambil nomor jurnal.
    def test_journal_validation_does_not_consume_number(self):
        with self.assertRaises(APIError):
            self.ledger.create_journal(
                {
                    "tanggal": "2026-12-01",
                    "keterangan": "Tidak seimbang",
                    "baris": [
                        {"akun": "1102", "debit": 100, "kredit": 0},
                        {"akun": "1201", "debit": 0, "kredit": 99},
                    ],
                }
            )
        result = self.ledger.create_journal(
            {
                "tanggal": "2026-12-01",
                "keterangan": "Seimbang",
                "baris": [
                    {"akun": "1102", "debit": 100, "kredit": 0},
                    {"akun": "1201", "debit": 0, "kredit": 100},
                ],
            }
        )
        self.assertEqual(result["nomor"], "JV/2026-12/0001")

    # Jurnal yang dibuat bersamaan harus mendapat nomor berbeda dan tetap berurutan.
    def test_concurrent_journals_get_gapless_unique_numbers(self):
        barrier = threading.Barrier(50)

        def create(number):
            barrier.wait()
            return self.ledger.create_journal(
                {
                    "tanggal": "2026-12-05",
                    "keterangan": f"Jurnal {number}",
                    "baris": [
                        {"akun": "1102", "debit": 100, "kredit": 0},
                        {"akun": "1201", "debit": 0, "kredit": 100},
                    ],
                }
            )["nomor"]

        with ThreadPoolExecutor(max_workers=50) as pool:
            numbers = list(pool.map(create, range(50)))
        self.assertEqual(len(set(numbers)), 50)
        self.assertEqual(
            sorted(numbers),
            [f"JV/2026-12/{number:04d}" for number in range(1, 51)],
        )
        self.assertTrue(self.ledger.reconcile("2026-12")["cocok"])

    # Dua pembayaran pada waktu yang sama tidak boleh membayar invoice terlalu banyak.
    def test_concurrent_invoice_payments_cannot_overpay(self):
        invoice = self.invoice()
        barrier = threading.Barrier(2)

        def pay():
            barrier.wait()
            try:
                self.ledger.create_receipt(
                    {
                        "tanggal": "2026-12-10",
                        "jumlah": 4_000_000,
                        "nomor_invoice": invoice["nomor"],
                    }
                )
                return "ok"
            except APIError:
                return "rejected"

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: pay(), range(2)))
        self.assertCountEqual(results, ["ok", "rejected"])
        with self.assertRaises(APIError):
            self.ledger.void_document(
                {"nomor": invoice["nomor"], "tanggal": "2026-12-11"}
            )
        self.assertTrue(self.ledger.reconcile("2026-12")["cocok"])

    # Pastikan status invoice berubah dengan benar saat dibayar atau dibatalkan.
    def test_invoice_status_covers_required_states(self):
        invoice = self.invoice(amount=1_000_000)
        self.assertEqual(
            self.ledger.list_invoices("2026-12")[0]["status"],
            "belum bayar",
        )
        self.ledger.create_receipt(
            {
                "tanggal": "2026-12-10",
                "jumlah": 400_000,
                "nomor_invoice": invoice["nomor"],
            }
        )
        self.assertEqual(
            self.ledger.list_invoices("2026-12")[0]["status"],
            "bayar sebagian",
        )
        self.ledger.create_receipt(
            {
                "tanggal": "2026-12-11",
                "jumlah": 600_000,
                "nomor_invoice": invoice["nomor"],
            }
        )
        self.assertEqual(
            self.ledger.list_invoices("2026-12")[0]["status"],
            "lunas",
        )
        cancelled = self.ledger.create_invoice(
            {
                "tanggal": "2026-12-12",
                "jatuh_tempo": "2026-12-31",
                "customer": "PT Contoh",
                "baris": [{"tipe": "JASA", "jumlah": 200_000}],
            }
        )
        self.ledger.void_document(
            {"nomor": cancelled["nomor"], "tanggal": "2026-12-13"}
        )
        self.assertEqual(
            self.ledger.list_invoices("2026-12")[1]["status"],
            "batal",
        )

    # Jurnal yang berjalan bersamaan tetap menghasilkan saldo yang benar.
    def test_concurrent_opposite_journals_preserve_final_balances(self):
        barrier = threading.Barrier(50)

        def create(index):
            barrier.wait()
            debit_account, credit_account = (
                ("1102", "1201") if index < 50 else ("1201", "1102")
            )
            return self.ledger.create_journal(
                {
                    "tanggal": "2026-12-06",
                    "keterangan": f"Jurnal silang {index}",
                    "baris": [
                        {"akun": debit_account, "debit": 1000, "kredit": 0},
                        {"akun": credit_account, "debit": 0, "kredit": 1000},
                    ],
                }
            )

        with ThreadPoolExecutor(max_workers=50) as pool:
            list(pool.map(create, range(100)))
        trial = self.ledger.trial_balance("2026-12")
        amounts = {row["code"]: row for row in trial["akun"]}
        self.assertEqual(amounts["1102"]["mutasi_debit"], 50_000)
        self.assertEqual(amounts["1102"]["mutasi_kredit"], 50_000)
        self.assertEqual(amounts["1201"]["mutasi_debit"], 50_000)
        self.assertEqual(amounts["1201"]["mutasi_kredit"], 50_000)
        self.assertEqual(amounts["1102"]["debit"], 0)
        self.assertEqual(amounts["1102"]["kredit"], 0)
        self.assertEqual(amounts["1201"]["debit"], 0)
        self.assertEqual(amounts["1201"]["kredit"], 0)
        self.assertTrue(self.ledger.reconcile("2026-12")["cocok"])

    # Pastikan tutup buku dan penyimpanan jurnal pada waktu bersamaan tidak merusak data.
    def test_close_and_journal_race_is_atomic(self):
        barrier = threading.Barrier(2)

        def post():
            barrier.wait()
            try:
                self.ledger.create_journal(
                    {
                        "tanggal": "2026-12-20",
                        "keterangan": "Berbarengan tutup buku",
                        "baris": [
                            {"akun": "1102", "debit": 100, "kredit": 0},
                            {"akun": "1201", "debit": 0, "kredit": 100},
                        ],
                    }
                )
                return "posted"
            except APIError:
                return "rejected"

        def close():
            barrier.wait()
            return self.ledger.close_period("2026-12")

        with ThreadPoolExecutor(max_workers=2) as pool:
            posting = pool.submit(post)
            closing = pool.submit(close)
            posting_result = posting.result()
            closing.result()
        self.assertIn(posting_result, ("posted", "rejected"))
        journals = self.ledger.list_journals("2026-12")
        self.assertEqual(len(journals), 1 if posting_result == "posted" else 0)
        self.assertTrue(self.ledger.reconcile("2026-12")["cocok"])

    # File yang sama tidak boleh diproses dua kali; baris yang memang berbeda tetap dihitung.
    def test_duplicate_upload_is_idempotent_but_identical_rows_are_preserved(self):
        self.invoice()
        content = (
            "Tanggal,Keterangan,Cabang,Jumlah,Tipe,Saldo\r\n"
            "12/12/2026,TRF PT CONTOH INV/2026/0001,0000,\"2,000,000.00\",CR,\"2,000,000.00\"\r\n"
            "12/12/2026,TRF PT CONTOH INV/2026/0001,0000,\"2,000,000.00\",CR,\"4,000,000.00\"\r\n"
            "12/12/2026,BYR VENDOR,0000,\"1,000,000.00\",DB,\"3,000,000.00\"\r\n"
        ).encode()
        barrier = threading.Barrier(2)

        def upload():
            barrier.wait()
            return self.ledger.upload_bank_csv(content)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: upload(), range(2)))
        self.assertEqual(sorted(result["diimpor"] for result in results), [0, 2])
        self.assertEqual(sum(result["dilewati"] for result in results), 4)
        self.assertEqual(len(self.ledger.list_journals("2026-12")), 3)
        self.assertTrue(self.ledger.reconcile("2026-12")["cocok"])

    # Jika ada baris CSV salah, batalkan seluruh proses dan jangan memakai nomor dokumen.
    def test_failed_upload_rolls_back_all_rows_and_sequence(self):
        content = (
            "Tanggal,Keterangan,Cabang,Jumlah,Tipe,Saldo\r\n"
            "12/12/2026,TRF PT CONTOH,0000,\"1,000,000.00\",CR,\"1,000,000.00\"\r\n"
            "invalid,TRF PT CONTOH,0000,\"1,000,000.00\",CR,\"2,000,000.00\"\r\n"
        ).encode()
        with self.assertRaises(APIError):
            self.ledger.upload_bank_csv(content)
        good = (
            "Tanggal,Keterangan,Cabang,Jumlah,Tipe,Saldo\r\n"
            "12/12/2026,TRF PT CONTOH,0000,\"1,000,000.00\",CR,\"1,000,000.00\"\r\n"
        ).encode()
        self.ledger.upload_bank_csv(good)
        self.assertEqual(self.ledger.list_journals("2026-12")[0]["nomor"], "JV/2026-12/0001")

    # Uang masuk yang awalnya tidak dikenal dapat dipasangkan ke customer dan invoice.
    def test_unidentified_bank_receipt_can_be_reclassified(self):
        invoice = self.invoice(amount=500_000)
        content = (
            "Tanggal,Keterangan,Cabang,Jumlah,Tipe,Saldo\r\n"
            "12/12/2026,TRANSFER BELUM DIKENAL,0000,\"1,000,000.00\",CR,\"1,000,000.00\"\r\n"
        ).encode()
        self.ledger.upload_bank_csv(content)
        receipt_number = "RCV/2026/0001"
        result = self.ledger.reclassify_receipt(
            {
                "nomor_penerimaan": receipt_number,
                "tanggal": "2026-12-13",
                "customer": "PT Contoh",
                "nomor_invoice": invoice["nomor"],
            }
        )
        self.assertEqual(result["dialokasikan"], 500_000)
        self.assertEqual(result["uang_muka"], 500_000)
        self.assertTrue(self.ledger.reconcile("2026-12")["cocok"])

    # Periksa pembagian biaya vendor dan pastikan jurnal ditolak setelah bulan ditutup.
    def test_vendor_rounding_and_close_race_safety(self):
        result = self.ledger.create_vendor_bill(
            {
                "tanggal": "2026-12-12",
                "vendor": "Kapal",
                "jumlah": 10_000_000,
                "do": [
                    {"do_id": "DO-1", "bobot": 1},
                    {"do_id": "DO-2", "bobot": 1},
                    {"do_id": "DO-3", "bobot": 1},
                ],
            }
        )
        self.assertEqual(
            [row["jumlah"] for row in result["alokasi"]],
            [3_333_334, 3_333_333, 3_333_333],
        )
        remainder_result = self.ledger.create_vendor_bill(
            {
                "tanggal": "2026-12-13",
                "vendor": "Kapal",
                "jumlah": 10,
                "do": [
                    {"do_id": "DO-1", "bobot": 1},
                    {"do_id": "DO-2", "bobot": 2},
                ],
            }
        )
        self.assertEqual(
            [row["jumlah"] for row in remainder_result["alokasi"]],
            [4, 6],
        )
        self.ledger.close_period("2026-12")
        with self.assertRaises(APIError):
            self.ledger.create_journal(
                {
                    "tanggal": "2026-12-13",
                    "keterangan": "Setelah tutup",
                    "baris": [
                        {"akun": "1102", "debit": 100, "kredit": 0},
                        {"akun": "1201", "debit": 0, "kredit": 100},
                    ],
                }
            )

    # Pastikan formulir upload dapat mengirim CSV dan menerima hasilnya.
    def test_wsgi_multipart_upload_endpoint(self):
        boundary = "exam-boundary"
        content = (
            "Tanggal,Keterangan,Cabang,Jumlah,Tipe,Saldo\r\n"
            "12/12/2026,TRF CUSTOMER,0000,\"1,000,000.00\",CR,\"1,000,000.00\"\r\n"
        ).encode()
        body = (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="file"; filename="bank.csv"\r\n'
            "Content-Type: text/csv\r\n\r\n"
        ).encode() + content + f"\r\n--{boundary}--\r\n".encode()
        app = SIAApplication(self.ledger)
        environ = {
            "REQUEST_METHOD": "POST",
            "PATH_INFO": "/api/mutasi/upload",
            "QUERY_STRING": "",
            "CONTENT_TYPE": f"multipart/form-data; boundary={boundary}",
            "CONTENT_LENGTH": str(len(body)),
            "wsgi.input": BytesIO(body),
        }
        response = {}

        def start_response(status, headers):
            response["status"] = status

        payload = b"".join(app(environ, start_response)).decode()
        self.assertEqual(response["status"], "201 Created")
        self.assertIn('"diimpor": 1', payload)

    # Pastikan halaman, tampilan, dan JavaScript bisa dibuka dari aplikasi.
    def test_frontend_and_assets_are_served(self):
        app = SIAApplication(self.ledger)
        for path, expected in (
            ("/", "Sistem Akuntansi"),
            ("/static/styles.css", "--navy"),
            ("/static/app.js", "refreshDashboard"),
        ):
            environ = {
                "REQUEST_METHOD": "GET",
                "PATH_INFO": path,
                "QUERY_STRING": "",
                "CONTENT_LENGTH": "0",
                "wsgi.input": BytesIO(b""),
            }
            response = {}
            body = b"".join(
                app(environ, lambda status, headers: response.update(status=status))
            ).decode()
            self.assertEqual(response["status"], "200 OK")
            self.assertIn(expected, body)

    # Pembatalan harus menyimpan jurnal lama, membuat jurnal kebalikan, dan menolak pembatalan ulang.
    def test_void_invoice_keeps_original_and_requires_reversal(self):
        invoice = self.invoice()
        result = self.ledger.void_document(
            {"nomor": invoice["nomor"], "tanggal": "2026-12-15"}
        )
        self.assertEqual(result["nomor_jurnal_pembalik"], "JV/2026-12/0002")
        self.assertEqual(len(self.ledger.list_journals("2026-12")), 2)
        with self.assertRaises(APIError):
            self.ledger.void_document(
                {"nomor": invoice["nomor"], "tanggal": "2026-12-16"}
            )
        self.assertTrue(self.ledger.reconcile("2026-12")["cocok"])


# Jalankan semua tes jika file ini dibuka langsung.
if __name__ == "__main__":
    unittest.main()
