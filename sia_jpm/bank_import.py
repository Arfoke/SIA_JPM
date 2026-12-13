import csv
import hashlib
import io
from datetime import datetime, timezone

from .constants import INVOICE_PATTERN
from .errors import APIError
from .validation import _csv_amount, _csv_date


# Membaca file CSV dari bank. Baris uang masuk dicatat, file yang sama tidak dihitung dua kali.
class BankImportMixin:
    # Menerima isi file yang dipilih pengguna, lalu mulai memeriksa dan mencatat isinya.
    def upload_bank_csv(self, content):
        # Buat kode khusus dari isi file. Jika isinya sama, kodenya juga sama.
        file_hash = hashlib.sha256(content).hexdigest()
        try:
            text = content.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise APIError("File CSV harus menggunakan UTF-8.") from None
        # Baca file sebagai tabel, supaya isi tiap kolom bisa dicari dengan nama kolom.
        reader = csv.DictReader(io.StringIO(text, newline=""))
        required = {"Tanggal", "Keterangan", "Jumlah", "Tipe"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise APIError("Header CSV wajib memuat Tanggal, Keterangan, Jumlah, dan Tipe.")
        rows = list(reader)
        if any(None in row for row in rows):
            raise APIError("Ada baris CSV dengan jumlah kolom yang tidak sesuai.")
        with self._transaction() as connection:
            # Catat file ini. Kalau file dengan isi sama pernah diproses, jangan catat ulang.
            batch = connection.execute(
                self.database.ignore_insert(
                    "imported_batches", ("file_hash", "row_count", "imported_at")
                ),
                (
                    file_hash,
                    len(rows),
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                ),
            )
            if batch.rowcount == 0:
                existing = connection.execute(
                    "SELECT row_count FROM imported_batches WHERE file_hash = ?"
                    + self.database.for_update(),
                    (file_hash,),
                ).fetchone()
                return {"diimpor": 0, "dilewati": existing["row_count"], "duplikat_file": True}
            imported = skipped = 0
            # Periksa isi file baris demi baris. CR berarti uang masuk dan akan dicatat.
            for row_number, row in enumerate(rows, 1):
                transaction_type = (row.get("Tipe") or "").strip().upper()
                receipt_number = None
                if transaction_type == "CR":
                    receipt_date = _csv_date(row.get("Tanggal") or "")
                    amount = _csv_amount(row.get("Jumlah") or "")
                    description = row.get("Keterangan") or ""
                    # Cari nomor invoice di kolom keterangan agar uang masuk bisa dipasangkan ke tagihan.
                    match = INVOICE_PATTERN.search(description)
                    invoice_number = match.group(0).upper() if match else None
                    if invoice_number:
                        invoice = connection.execute(
                            "SELECT customer FROM invoices WHERE number = ? AND status = 'POSTED'",
                            (invoice_number,),
                        ).fetchone()
                        if invoice is None:
                            raise APIError(
                                f"Baris {row_number}: invoice {invoice_number} tidak ditemukan."
                            )
                        result = self._record_receipt(
                            connection,
                            receipt_date,
                            amount,
                            invoice["customer"],
                            invoice_number,
                        )
                    else:
                        result = self._record_receipt(
                            connection, receipt_date, amount, suspense=True
                        )
                    receipt_number = result["nomor"]
                    imported += 1
                else:
                    # Selain CR, misalnya DB (uang keluar), tidak dicatat sebagai penerimaan.
                    skipped += 1
                # Catat baris yang sudah diperiksa agar sistem tahu bagian file yang sudah diproses.
                connection.execute(
                    "INSERT INTO imported_rows(file_hash, source_row_number, receipt_number) "
                    "VALUES (?, ?, ?)",
                    (file_hash, row_number, receipt_number),
                )
        # Beri tahu berapa baris yang dicatat, dilewati, dan apakah file pernah diproses.
        return {"diimpor": imported, "dilewati": skipped, "duplikat_file": False}
