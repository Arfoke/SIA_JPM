import sqlite3
import ssl

from .config import MySQLConfig

# MySQL dipakai untuk aplikasi; SQLite juga tersedia, terutama untuk tes.
try:
    import pymysql
    from pymysql.cursors import DictCursor
except ImportError:
    pymysql = None
    DictCursor = None


# Catat jenis kesalahan database yang mungkin perlu ditampilkan oleh aplikasi.
if pymysql:
    DB_INTEGRITY_ERRORS = (sqlite3.IntegrityError, pymysql.err.IntegrityError)
else:
    DB_INTEGRITY_ERRORS = (sqlite3.IntegrityError,)


# Menyamakan cara aplikasi mengirim perintah ke MySQL dan SQLite.
class MySQLConnection:
    def __init__(self, connection):
        # Simpan sambungan MySQL yang sudah dibuka.
        self.raw = connection

    def execute(self, query, parameters=()):
        # Jalankan satu perintah database. Tanda ? diganti dengan tanda yang dipakai MySQL.
        cursor = self.raw.cursor()
        cursor.execute(query.replace("?", "%s"), parameters)
        return cursor

    def executemany(self, query, parameters):
        # Jalankan perintah yang sama untuk banyak baris, misalnya saat mengisi daftar akun.
        cursor = self.raw.cursor()
        cursor.executemany(query.replace("?", "%s"), parameters)
        return cursor

    def begin(self):
        # Mulai menyimpan beberapa perubahan sebagai satu pekerjaan.
        self.raw.begin()

    def commit(self):
        # Sahkan perubahan setelah semua langkah berhasil.
        self.raw.commit()

    def rollback(self):
        # Batalkan perubahan jika salah satu langkah gagal.
        self.raw.rollback()

    def close(self):
        # Tutup sambungan MySQL setelah selesai dipakai.
        self.raw.close()


class Database:
    # Menyimpan pilihan database dan informasi untuk menyambungkannya.
    def __init__(self, dialect, db_path=None, mysql_config=None):
        self.dialect = dialect
        self.db_path = db_path
        self.mysql_config = mysql_config

    @classmethod
    # Siapkan SQLite. Umumnya dipakai saat menjalankan tes.
    def sqlite(cls, db_path):
        return cls("sqlite", db_path=db_path)

    @classmethod
    # Ambil alamat dan akun MySQL dari pengaturan komputer.
    def mysql_from_environment(cls):
        return cls("mysql", mysql_config=MySQLConfig())

    def connect(self):
        # Jika memakai SQLite, buka file database dan aktifkan pemeriksaan hubungan antar tabel.
        if self.dialect == "sqlite":
            connection = sqlite3.connect(
                self.db_path, timeout=30, isolation_level=None, check_same_thread=False
            )
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA busy_timeout = 30000")
            return connection
        if pymysql is None:
            raise RuntimeError(
                "Driver MySQL belum tersedia. Jalankan: pip install -r requirements.txt"
            )
        config = self.mysql_config
        tls_context = ssl.create_default_context() if config.ssl else None
        # Jika memakai MySQL, sambungkan dan atur hasil agar bisa dibaca memakai nama kolom.
        raw = pymysql.connect(
            host=config.host,
            port=config.port,
            user=config.user,
            password=config.password,
            database=config.database,
            ssl=tls_context,
            charset="utf8mb4",
            cursorclass=DictCursor,
            autocommit=False,
            connect_timeout=5,
        )
        return MySQLConnection(raw)

    def begin(self, connection):
        # Mulai proses penyimpanan sesuai jenis database yang digunakan.
        if self.dialect == "sqlite":
            connection.execute("BEGIN IMMEDIATE")
        else:
            connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            connection.begin()

    def for_update(self):
        # Saat memakai MySQL, kunci baris yang sedang diproses agar tidak diubah bersamaan.
        return " FOR UPDATE" if self.dialect == "mysql" else ""

    def ignore_insert(self, table, columns):
        # Siapkan perintah untuk menambah data, tetapi abaikan jika data yang sama sudah ada.
        names = ", ".join(columns)
        placeholders = ", ".join("?" for _ in columns)
        if self.dialect == "sqlite":
            return f"INSERT OR IGNORE INTO {table} ({names}) VALUES ({placeholders})"
        return f"INSERT IGNORE INTO {table} ({names}) VALUES ({placeholders})"

    def balance_upsert(self):
        # Siapkan perintah untuk menambah saldo bulan tertentu.
        if self.dialect == "sqlite":
            return (
                "INSERT INTO monthly_balances(month, account_code, debit, credit) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(month, account_code) DO UPDATE SET "
                "debit = debit + excluded.debit, credit = credit + excluded.credit"
            )
        return (
            "INSERT INTO monthly_balances(month, account_code, debit, credit) "
            "VALUES (?, ?, ?, ?) ON DUPLICATE KEY UPDATE "
            "debit = debit + VALUES(debit), credit = credit + VALUES(credit)"
        )

    def initialize(self, accounts):
        # Buat semua tabel dan isi daftar akun awal jika belum tersedia.
        connection = self.connect()
        try:
            if self.dialect == "sqlite":
                self._create_sqlite_tables(connection)
            else:
                self._create_mysql_tables(connection)
            insert = self.ignore_insert("accounts", ("code", "name", "postable"))
            connection.executemany(
                insert,
                [(code, name, postable) for code, (name, postable) in accounts.items()],
            )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    @staticmethod
    def _create_sqlite_tables(connection):
        # Buat semua tempat penyimpanan data untuk SQLite.
        # PRIMARY KEY = nomor/kode unik; NOT NULL = wajib diisi;
        # REFERENCES = nilainya harus ada di tabel yang dirujuk;
        # CHECK = nilai harus mengikuti aturan yang ditulis.
        connection.executescript(
            """
            -- Daftar akun yang dipakai untuk mencatat transaksi.
            -- CREATE TABLE IF NOT EXISTS berarti buat tabel ini jika belum ada.
            CREATE TABLE IF NOT EXISTS accounts (
                code TEXT PRIMARY KEY, -- Kode akun; PRIMARY KEY berarti tidak boleh sama.
                name TEXT NOT NULL, -- Nama akun; NOT NULL berarti wajib diisi.
                postable INTEGER NOT NULL CHECK (postable IN (0, 1)) -- 1 boleh dipakai transaksi, 0 hanya judul kelompok.
            );
            -- Penghitung nomor otomatis untuk jurnal, invoice, penerimaan, dan tagihan vendor.
            CREATE TABLE IF NOT EXISTS sequences (
                kind TEXT NOT NULL, -- Jenis nomor, misalnya JV untuk jurnal atau INV untuk invoice.
                period TEXT NOT NULL, -- Periode nomor, misalnya bulan 2026-12 atau tahun 2026.
                value INTEGER NOT NULL CHECK (value >= 0), -- Nomor urut terakhir yang sudah dipakai.
                PRIMARY KEY (kind, period) -- Kombinasi jenis dan periode hanya boleh punya satu penghitung.
            );
            -- Menyimpan bulan pembukuan dan tanda apakah bulan sudah ditutup.
            CREATE TABLE IF NOT EXISTS periods (
                month TEXT PRIMARY KEY, -- Bulan pembukuan, misalnya 2026-12.
                is_closed INTEGER NOT NULL DEFAULT 0 CHECK (is_closed IN (0, 1)), -- 0 masih buka, 1 sudah tutup.
                closed_at TEXT -- Waktu bulan ditutup; kosong jika belum ditutup.
            );
            -- Bagian utama jurnal: nomor, tanggal, keterangan, dan asal dokumennya.
            CREATE TABLE IF NOT EXISTS journals (
                number TEXT PRIMARY KEY, -- Nomor jurnal yang unik.
                entry_date TEXT NOT NULL, -- Tanggal jurnal.
                description TEXT NOT NULL, -- Keterangan transaksi.
                source_type TEXT NOT NULL, -- Asal jurnal, misalnya jurnal manual, invoice, atau penerimaan.
                source_number TEXT -- Nomor dokumen asal jika jurnal dibuat oleh fitur lain.
            );
            -- Rincian setiap jurnal: akun, debit, dan kredit.
            CREATE TABLE IF NOT EXISTS journal_lines (
                id INTEGER PRIMARY KEY, -- Nomor baris otomatis.
                journal_number TEXT NOT NULL REFERENCES journals(number), -- Jurnal yang memiliki baris ini.
                line_no INTEGER NOT NULL, -- Urutan baris di dalam jurnal.
                account_code TEXT NOT NULL REFERENCES accounts(code), -- Akun yang dipakai pada baris ini.
                debit INTEGER NOT NULL CHECK (debit >= 0), -- Nilai debit; tidak boleh minus.
                credit INTEGER NOT NULL CHECK (credit >= 0), -- Nilai kredit; tidak boleh minus.
                UNIQUE (journal_number, line_no), -- Nomor urut baris tidak boleh dobel dalam satu jurnal.
                CHECK ((debit > 0 AND credit = 0) OR (credit > 0 AND debit = 0))
                -- Aturan di atas: satu baris hanya boleh berisi debit atau kredit.
            );
            -- Ringkasan jumlah debit/kredit tiap akun untuk setiap bulan.
            CREATE TABLE IF NOT EXISTS monthly_balances (
                month TEXT NOT NULL, -- Bulan saldo, misalnya 2026-12.
                account_code TEXT NOT NULL REFERENCES accounts(code), -- Akun yang saldonya diringkas.
                debit INTEGER NOT NULL DEFAULT 0 CHECK (debit >= 0), -- Total debit akun pada bulan itu.
                credit INTEGER NOT NULL DEFAULT 0 CHECK (credit >= 0), -- Total kredit akun pada bulan itu.
                PRIMARY KEY (month, account_code) -- Satu akun punya satu ringkasan untuk tiap bulan.
            );
            -- Bagian utama invoice: customer, tanggal, jatuh tempo, total, dan status.
            CREATE TABLE IF NOT EXISTS invoices (
                number TEXT PRIMARY KEY, -- Nomor invoice yang unik.
                customer TEXT NOT NULL, -- Nama customer yang ditagih.
                invoice_date TEXT NOT NULL, -- Tanggal invoice dibuat.
                due_date TEXT NOT NULL, -- Batas waktu pembayaran invoice.
                total INTEGER NOT NULL CHECK (total > 0), -- Total tagihan; harus lebih dari nol.
                status TEXT NOT NULL CHECK (status IN ('POSTED', 'VOID'))
                -- POSTED berarti aktif; VOID berarti dibatalkan.
            );
            -- Rincian invoice, misalnya baris JASA atau TALANGAN.
            CREATE TABLE IF NOT EXISTS invoice_lines (
                id INTEGER PRIMARY KEY, -- Nomor baris otomatis.
                invoice_number TEXT NOT NULL REFERENCES invoices(number), -- Invoice pemilik baris ini.
                line_no INTEGER NOT NULL, -- Urutan rincian di invoice.
                line_type TEXT NOT NULL CHECK (line_type IN ('JASA', 'TALANGAN')), -- Jenis tagihan.
                amount INTEGER NOT NULL CHECK (amount > 0), -- Nilai baris; harus lebih dari nol.
                UNIQUE (invoice_number, line_no) -- Urutan rincian tidak boleh dobel dalam satu invoice.
            );
            -- Catatan uang yang diterima, termasuk customer dan nomor jurnalnya.
            CREATE TABLE IF NOT EXISTS receipts (
                number TEXT PRIMARY KEY, -- Nomor penerimaan yang unik.
                receipt_date TEXT NOT NULL, -- Tanggal uang diterima.
                customer TEXT, -- Nama pemilik uang; boleh kosong jika belum diketahui.
                invoice_number TEXT REFERENCES invoices(number), -- Invoice yang dibayar, jika sudah diketahui.
                amount INTEGER NOT NULL CHECK (amount > 0), -- Jumlah uang yang diterima.
                status TEXT NOT NULL CHECK (status IN ('POSTED', 'VOID')), -- POSTED aktif; VOID dibatalkan.
                journal_number TEXT NOT NULL REFERENCES journals(number), -- Jurnal awal untuk penerimaan ini.
                reclass_journal TEXT REFERENCES journals(number) -- Jurnal yang mengubah uang belum dikenal.
            );
            -- Menghubungkan penerimaan uang dengan invoice yang dibayar.
            CREATE TABLE IF NOT EXISTS receipt_allocations (
                receipt_number TEXT NOT NULL REFERENCES receipts(number), -- Nomor uang masuk yang dialokasikan.
                invoice_number TEXT NOT NULL REFERENCES invoices(number), -- Invoice yang menerima pembayaran.
                amount INTEGER NOT NULL CHECK (amount > 0), -- Jumlah pembayaran untuk invoice itu.
                PRIMARY KEY (receipt_number, invoice_number)
            );
            -- Bagian utama tagihan vendor dan jurnal yang mencatatnya.
            CREATE TABLE IF NOT EXISTS vendor_bills (
                number TEXT PRIMARY KEY, -- Nomor tagihan vendor yang unik.
                vendor TEXT NOT NULL, -- Nama vendor yang mengirim tagihan.
                bill_date TEXT NOT NULL, -- Tanggal tagihan vendor.
                total INTEGER NOT NULL CHECK (total > 0), -- Jumlah tagihan; harus lebih dari nol.
                status TEXT NOT NULL CHECK (status IN ('POSTED', 'VOID')),
                journal_number TEXT NOT NULL REFERENCES journals(number)
            );
            -- Bagian biaya vendor yang dibebankan ke masing-masing DO.
            CREATE TABLE IF NOT EXISTS vendor_bill_dos (
                bill_number TEXT NOT NULL REFERENCES vendor_bills(number), -- Tagihan vendor yang dibagi.
                delivery_order TEXT NOT NULL, -- Nomor DO yang mendapat bagian biaya.
                amount INTEGER NOT NULL CHECK (amount > 0), -- Biaya yang dibebankan ke DO tersebut.
                PRIMARY KEY (bill_number, delivery_order)
            );
            -- Riwayat dokumen yang dibatalkan dan nomor jurnal pembaliknya.
            CREATE TABLE IF NOT EXISTS voided_documents (
                original_number TEXT PRIMARY KEY, -- Nomor dokumen yang dibatalkan.
                reversal_journal TEXT NOT NULL REFERENCES journals(number)
                -- Nomor jurnal baru yang membalik nilai dokumen tersebut.
            );
            -- Catatan file CSV yang pernah diunggah, agar file sama tidak diproses ulang.
            CREATE TABLE IF NOT EXISTS imported_batches (
                file_hash TEXT PRIMARY KEY, -- Kode dari isi file; dipakai untuk mengenali file yang sama.
                row_count INTEGER NOT NULL CHECK (row_count >= 0), -- Jumlah baris dalam file.
                imported_at TEXT NOT NULL -- Waktu file diproses.
            );
            -- Catatan tiap baris dari file CSV dan penerimaan yang dibuat dari baris itu.
            CREATE TABLE IF NOT EXISTS imported_rows (
                file_hash TEXT NOT NULL REFERENCES imported_batches(file_hash), -- File asal baris ini.
                source_row_number INTEGER NOT NULL, -- Nomor baris di dalam file CSV.
                receipt_number TEXT REFERENCES receipts(number), -- Penerimaan yang dibuat, jika barisnya CR.
                PRIMARY KEY (file_hash, source_row_number)
            );
            """
        )

    @staticmethod
    def _create_mysql_tables(connection):
        # Buat tabel yang sama seperti di atas, tetapi dengan bentuk perintah MySQL.
        # Keterangan setiap tabel sama dengan keterangan pada bagian SQLite.
        # VARCHAR/CHAR adalah teks, BIGINT angka besar, dan AUTO_INCREMENT membuat nomor baris otomatis.
        statements = [
            # Daftar akun transaksi.
            """CREATE TABLE IF NOT EXISTS accounts (
                code VARCHAR(10) PRIMARY KEY, name VARCHAR(255) NOT NULL,
                postable TINYINT NOT NULL CHECK (postable IN (0, 1))
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
            # Penghitung nomor otomatis per jenis dokumen dan periode.
            """CREATE TABLE IF NOT EXISTS sequences (
                kind VARCHAR(10) NOT NULL, period VARCHAR(10) NOT NULL,
                value BIGINT NOT NULL CHECK (value >= 0),
                PRIMARY KEY (kind, period)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
            # Status buka/tutup setiap bulan pembukuan.
            """CREATE TABLE IF NOT EXISTS periods (
                month CHAR(7) PRIMARY KEY, is_closed TINYINT NOT NULL DEFAULT 0,
                closed_at VARCHAR(40)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
            # Informasi utama setiap jurnal.
            """CREATE TABLE IF NOT EXISTS journals (
                number VARCHAR(40) PRIMARY KEY, entry_date CHAR(10) NOT NULL,
                description TEXT NOT NULL, source_type VARCHAR(30) NOT NULL,
                source_number VARCHAR(40)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
            # Baris akun, debit, dan kredit dari setiap jurnal.
            """CREATE TABLE IF NOT EXISTS journal_lines (
                id BIGINT AUTO_INCREMENT PRIMARY KEY,
                journal_number VARCHAR(40) NOT NULL, line_no INT NOT NULL,
                account_code VARCHAR(10) NOT NULL, debit BIGINT NOT NULL CHECK (debit >= 0),
                credit BIGINT NOT NULL CHECK (credit >= 0),
                UNIQUE KEY uq_journal_line (journal_number, line_no),
                FOREIGN KEY (journal_number) REFERENCES journals(number),
                FOREIGN KEY (account_code) REFERENCES accounts(code),
                CHECK ((debit > 0 AND credit = 0) OR (credit > 0 AND debit = 0))
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
            # Ringkasan saldo bulanan per akun.
            """CREATE TABLE IF NOT EXISTS monthly_balances (
                month CHAR(7) NOT NULL, account_code VARCHAR(10) NOT NULL,
                debit BIGINT NOT NULL DEFAULT 0 CHECK (debit >= 0),
                credit BIGINT NOT NULL DEFAULT 0 CHECK (credit >= 0),
                PRIMARY KEY (month, account_code),
                FOREIGN KEY (account_code) REFERENCES accounts(code)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
            # Informasi utama invoice customer.
            """CREATE TABLE IF NOT EXISTS invoices (
                number VARCHAR(40) PRIMARY KEY, customer VARCHAR(255) NOT NULL,
                invoice_date CHAR(10) NOT NULL, due_date CHAR(10) NOT NULL,
                total BIGINT NOT NULL CHECK (total > 0),
                status VARCHAR(10) NOT NULL CHECK (status IN ('POSTED', 'VOID'))
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
            # Rincian jasa dan talangan dalam invoice.
            """CREATE TABLE IF NOT EXISTS invoice_lines (
                id BIGINT AUTO_INCREMENT PRIMARY KEY, invoice_number VARCHAR(40) NOT NULL,
                line_no INT NOT NULL, line_type VARCHAR(10) NOT NULL,
                amount BIGINT NOT NULL CHECK (amount > 0),
                UNIQUE KEY uq_invoice_line (invoice_number, line_no),
                FOREIGN KEY (invoice_number) REFERENCES invoices(number),
                CHECK (line_type IN ('JASA', 'TALANGAN'))
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
            # Catatan penerimaan uang dari customer atau bank.
            """CREATE TABLE IF NOT EXISTS receipts (
                number VARCHAR(40) PRIMARY KEY, receipt_date CHAR(10) NOT NULL,
                customer VARCHAR(255), invoice_number VARCHAR(40), amount BIGINT NOT NULL CHECK (amount > 0),
                status VARCHAR(10) NOT NULL CHECK (status IN ('POSTED', 'VOID')),
                journal_number VARCHAR(40) NOT NULL, reclass_journal VARCHAR(40),
                FOREIGN KEY (invoice_number) REFERENCES invoices(number),
                FOREIGN KEY (journal_number) REFERENCES journals(number),
                FOREIGN KEY (reclass_journal) REFERENCES journals(number)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
            # Hubungan antara penerimaan uang dan invoice yang dibayar.
            """CREATE TABLE IF NOT EXISTS receipt_allocations (
                receipt_number VARCHAR(40) NOT NULL, invoice_number VARCHAR(40) NOT NULL,
                amount BIGINT NOT NULL CHECK (amount > 0),
                PRIMARY KEY (receipt_number, invoice_number),
                FOREIGN KEY (receipt_number) REFERENCES receipts(number),
                FOREIGN KEY (invoice_number) REFERENCES invoices(number)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
            # Informasi utama tagihan vendor.
            """CREATE TABLE IF NOT EXISTS vendor_bills (
                number VARCHAR(40) PRIMARY KEY, vendor VARCHAR(255) NOT NULL,
                bill_date CHAR(10) NOT NULL, total BIGINT NOT NULL CHECK (total > 0),
                status VARCHAR(10) NOT NULL CHECK (status IN ('POSTED', 'VOID')),
                journal_number VARCHAR(40) NOT NULL,
                FOREIGN KEY (journal_number) REFERENCES journals(number)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
            # Rincian bagian biaya yang masuk ke setiap DO.
            """CREATE TABLE IF NOT EXISTS vendor_bill_dos (
                bill_number VARCHAR(40) NOT NULL, delivery_order VARCHAR(100) NOT NULL,
                amount BIGINT NOT NULL CHECK (amount > 0),
                PRIMARY KEY (bill_number, delivery_order),
                FOREIGN KEY (bill_number) REFERENCES vendor_bills(number)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
            # Riwayat pembatalan dokumen dan jurnal pembaliknya.
            """CREATE TABLE IF NOT EXISTS voided_documents (
                original_number VARCHAR(40) PRIMARY KEY, reversal_journal VARCHAR(40) NOT NULL,
                FOREIGN KEY (reversal_journal) REFERENCES journals(number)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
            # Daftar file CSV yang sudah pernah diunggah.
            """CREATE TABLE IF NOT EXISTS imported_batches (
                file_hash CHAR(64) PRIMARY KEY, row_count BIGINT NOT NULL CHECK (row_count >= 0),
                imported_at VARCHAR(40) NOT NULL
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
            # Riwayat setiap baris dari file CSV.
            """CREATE TABLE IF NOT EXISTS imported_rows (
                file_hash CHAR(64) NOT NULL, source_row_number INT NOT NULL, receipt_number VARCHAR(40),
                PRIMARY KEY (file_hash, source_row_number),
                FOREIGN KEY (file_hash) REFERENCES imported_batches(file_hash),
                FOREIGN KEY (receipt_number) REFERENCES receipts(number)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
        ]
        # Jalankan perintah satu per satu sampai semua tabel siap.
        for statement in statements:
            connection.execute(statement)
