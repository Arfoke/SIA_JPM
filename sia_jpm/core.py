import os
from contextlib import contextmanager

from .constants import ACCOUNTS
from .database import Database
from .errors import APIError
from .validation import _text


# Bantuan yang dipakai bersama oleh semua fitur akuntansi.
class LedgerCore:
    # Pilih database yang akan dipakai, lalu siapkan tabel dan daftar akun.
    def __init__(self, db_path=None, database=None):
        if database is not None:
            self.database = database
        elif db_path is not None:
            parent = os.path.dirname(os.path.abspath(db_path))
            os.makedirs(parent, exist_ok=True)
            self.database = Database.sqlite(db_path)
        else:
            self.database = Database.mysql_from_environment()
        self._initialize()

    # Hubungkan aplikasi ke database.
    def _connect(self):
        return self.database.connect()

    # Jika semua langkah berhasil, simpan semuanya. Jika ada yang gagal, batalkan semuanya.
    @contextmanager
    def _transaction(self):
        connection = self._connect()
        try:
            self.database.begin(connection)
            yield connection
            connection.commit()
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    # Siapkan tabel dan akun dasar saat aplikasi mulai.
    def _initialize(self):
        self.database.initialize(ACCOUNTS)

    # Membuat nomor dokumen berikutnya, misalnya JV/2026-12/0001.
    def _next_number(self, connection, kind, period):
        # Siapkan penghitung jika belum ada, lalu baca nomor terakhir agar tidak terpakai dua kali.
        connection.execute(
            self.database.ignore_insert("sequences", ("kind", "period", "value")),
            (kind, period, 0),
        )
        row = connection.execute(
            "SELECT value FROM sequences WHERE kind = ? AND period = ?"
            + self.database.for_update(),
            (kind, period),
        ).fetchone()
        value = row["value"] + 1
        # Simpan angka baru sebelum membuat nomor dokumen.
        connection.execute(
            "UPDATE sequences SET value = ? WHERE kind = ? AND period = ?",
            (value, kind, period),
        )
        if kind == "JV":
            return f"JV/{period}/{value:04d}"
        prefix = {"INV": "INV", "RCV": "RCV", "BILL": "BILL"}[kind]
        return f"{prefix}/{period}/{value:04d}"

    # Memastikan bulan yang dipakai belum ditutup.
    def _ensure_open(self, connection, entry_date):
        month = entry_date[:7]
        connection.execute(
            self.database.ignore_insert("periods", ("month", "is_closed", "closed_at")),
            (month, 0, None),
        )
        period = connection.execute(
            "SELECT is_closed FROM periods WHERE month = ?" + self.database.for_update(),
            (month,),
        ).fetchone()
        if period["is_closed"]:
            raise APIError(f"Periode {month} sudah ditutup; jurnal ditolak.", 409)

    # Periksa jurnal, beri nomor, simpan baris-barisnya, lalu perbarui saldo akun.
    def _post_journal(
        self, connection, entry_date, description, lines, source_type, source_number=None
    ):
        self._ensure_open(connection, entry_date)
        # Jurnal harus punya sedikitnya dua baris.
        if not isinstance(lines, list) or len(lines) < 2:
            raise APIError("Jurnal minimal harus memiliki dua baris.")
        normalized = []
        total_debit = total_credit = 0
        # Periksa setiap baris: akun harus bisa dipakai, dan jumlahnya harus benar.
        for index, line in enumerate(lines, 1):
            if not isinstance(line, dict):
                raise APIError(f"Baris jurnal ke-{index} tidak valid.")
            account = _text(line.get("akun"), f"Akun baris ke-{index}")
            account_row = connection.execute(
                "SELECT postable FROM accounts WHERE code = ?", (account,)
            ).fetchone()
            if account_row is None or not account_row["postable"]:
                raise APIError(f"Akun {account} tidak ditemukan atau merupakan akun induk.")
            debit, credit = line.get("debit", 0), line.get("kredit", 0)
            for value, side in ((debit, "debit"), (credit, "kredit")):
                if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                    raise APIError(f"{side.capitalize()} baris ke-{index} harus rupiah bulat dan tidak minus.")
            if (debit > 0) == (credit > 0):
                raise APIError(f"Baris ke-{index} harus mengisi tepat satu sisi debit atau kredit.")
            total_debit += debit
            total_credit += credit
            normalized.append((account, debit, credit))
        # Jumlah debit dan kredit harus sama, dan tidak boleh sama-sama nol.
        if total_debit == 0 or total_debit != total_credit:
            raise APIError("Total debit harus sama dengan total kredit dan tidak boleh nol.")

        number = self._next_number(connection, "JV", entry_date[:7])
        # Simpan jurnal dan baris-barisnya, lalu tambahkan nilainya ke saldo bulan tersebut.
        connection.execute(
            "INSERT INTO journals(number, entry_date, description, source_type, source_number) "
            "VALUES (?, ?, ?, ?, ?)",
            (number, entry_date, description, source_type, source_number),
        )
        upsert_balance = self.database.balance_upsert()
        for line_no, (account, debit, credit) in enumerate(normalized, 1):
            connection.execute(
                "INSERT INTO journal_lines(journal_number, line_no, account_code, debit, credit) "
                "VALUES (?, ?, ?, ?, ?)",
                (number, line_no, account, debit, credit),
            )
            connection.execute(
                upsert_balance,
                (entry_date[:7], account, debit, credit),
            )
        return number

    # Hitung sisa tagihan setelah dikurangi pembayaran yang belum dibatalkan.
    def _outstanding(self, connection, invoice_number):
        invoice = connection.execute(
            "SELECT total FROM invoices WHERE number = ? AND status = 'POSTED'"
            + self.database.for_update(),
            (invoice_number,),
        ).fetchone()
        if invoice is None:
            raise APIError(f"Invoice {invoice_number} tidak ditemukan atau sudah batal.", 404)
        # Jumlahkan pembayaran yang masih berlaku.
        paid = connection.execute(
            "SELECT COALESCE(SUM(a.amount), 0) AS paid FROM receipt_allocations a "
            "JOIN receipts r ON r.number = a.receipt_number "
            "WHERE a.invoice_number = ? AND r.status = 'POSTED'",
            (invoice_number,),
        ).fetchone()["paid"]
        return invoice["total"] - paid

    @staticmethod
    # Cari tagihan customer yang belum lunas dan jatuh temponya paling dekat.
    def _oldest_invoice(connection, customer):
        return connection.execute(
            "SELECT i.number FROM invoices i WHERE i.customer = ? AND i.status = 'POSTED' "
            "AND i.total > (SELECT COALESCE(SUM(a.amount), 0) FROM receipt_allocations a "
            "JOIN receipts r ON r.number = a.receipt_number "
            "WHERE a.invoice_number = i.number AND r.status = 'POSTED') "
            "ORDER BY i.due_date, i.number LIMIT 1",
            (customer,),
        ).fetchone()
