# Dipakai untuk mengisi tanggal hari ini jika tanggal pembatalan tidak diberikan.
from datetime import date

# APIError dipakai untuk pesan kesalahan yang bisa dimengerti pengguna.
from .errors import APIError
# Fungsi untuk memeriksa tanggal dan teks wajib.
from .validation import _iso_date, _text


# Bagian ini mengurus pembatalan invoice, tagihan vendor, penerimaan, dan jurnal.
# Dokumen lama tidak dihapus; sistem membuat jurnal baru yang membalik angkanya.
class DocumentMixin:
    # Menerima nomor dokumen dan tanggal pembatalan, lalu menjalankan pembatalannya.
    def void_document(self, payload):
        # Ambil nomor dari formulir. Nomor wajib diisi.
        original_number = _text(payload.get("nomor"), "nomor")
        # Pakai tanggal dari formulir; jika kosong, gunakan tanggal hari ini.
        reversal_date = _iso_date(payload.get("tanggal") or date.today().isoformat(), "tanggal")

        # Semua langkah pembatalan disimpan bersama-sama agar tidak ada yang tersimpan sebagian.
        with self._transaction() as connection:
            # Periksa riwayat pembatalan agar dokumen yang sama tidak dibatalkan dua kali.
            if connection.execute(
                "SELECT 1 FROM voided_documents WHERE original_number = ?", (original_number,)
            ).fetchone():
                raise APIError(f"Dokumen {original_number} sudah dibatalkan.", 409)

            # Cari dokumen berdasarkan nomornya. Hanya dokumen yang masih aktif yang bisa diproses.
            invoice = connection.execute(
                "SELECT * FROM invoices WHERE number = ? AND status = 'POSTED'"
                + self.database.for_update(),
                (original_number,),
            ).fetchone()
            bill = connection.execute(
                "SELECT * FROM vendor_bills WHERE number = ? AND status = 'POSTED'",
                (original_number,),
            ).fetchone()
            receipt = connection.execute(
                "SELECT * FROM receipts WHERE number = ? AND status = 'POSTED'"
                + self.database.for_update(),
                (original_number,),
            ).fetchone()
            journal = connection.execute(
                "SELECT * FROM journals WHERE number = ?", (original_number,)
            ).fetchone()
            # Jika nomor tidak ditemukan di salah satu daftar, hentikan dengan pesan yang jelas.
            if not any((invoice, bill, receipt, journal)):
                raise APIError(f"Dokumen {original_number} tidak ditemukan.", 404)

            if invoice:
                # Invoice yang sudah dibayar tidak boleh dibatalkan lewat proses ini.
                allocations = connection.execute(
                    "SELECT COALESCE(SUM(a.amount), 0) AS paid FROM receipt_allocations a "
                    "JOIN receipts r ON r.number = a.receipt_number "
                    "WHERE a.invoice_number = ? AND r.status = 'POSTED'",
                    (original_number,),
                ).fetchone()["paid"]
                if allocations:
                    raise APIError("Invoice yang sudah menerima pembayaran tidak boleh dibatalkan.", 409)
                # Cari jurnal yang dibuat saat invoice ini diterbitkan.
                journal_number = connection.execute(
                    "SELECT number FROM journals WHERE source_type = 'INVOICE' AND source_number = ?",
                    (original_number,),
                ).fetchone()["number"]
            elif bill:
                # Tagihan vendor sudah menyimpan nomor jurnalnya, jadi pakai nomor tersebut.
                journal_number = bill["journal_number"]
            elif receipt:
                # Penerimaan yang sudah diperbaiki pemiliknya tidak bisa dibatalkan dengan cara ini.
                if receipt["reclass_journal"]:
                    raise APIError("Penerimaan yang sudah direklasifikasi tidak dapat dibatalkan.")
                if receipt["invoice_number"]:
                    # Pastikan invoice yang terkait tidak sedang diubah proses lain.
                    connection.execute(
                        "SELECT number FROM invoices WHERE number = ?"
                        + self.database.for_update(),
                        (receipt["invoice_number"],),
                    ).fetchone()
                journal_number = receipt["journal_number"]
            else:
                # Jika yang dipilih jurnal, tolak bila jurnal itu sendiri sudah merupakan pembatalan.
                if journal["source_type"] == "VOID":
                    raise APIError("Jurnal pembalik tidak dapat dibatalkan langsung.")
                journal_number = original_number

            # Baca baris jurnal lama. Contoh: debit Rp100 akan menjadi kredit Rp100.
            original_lines = connection.execute(
                "SELECT account_code, debit, credit FROM journal_lines "
                "WHERE journal_number = ? ORDER BY line_no",
                (journal_number,),
            ).fetchall()
            reversal_lines = [
                {"akun": line["account_code"], "debit": line["credit"], "kredit": line["debit"]}
                for line in original_lines
            ]

            # Buat jurnal baru dengan posisi debit/kredit yang ditukar.
            reversal = self._post_journal(
                connection,
                reversal_date,
                f"Pembatalan {original_number}",
                reversal_lines,
                "VOID",
                original_number,
            )
            # Simpan catatan bahwa dokumen ini telah dibatalkan dan nomor jurnal pembaliknya.
            connection.execute(
                "INSERT INTO voided_documents(original_number, reversal_journal) VALUES (?, ?)",
                (original_number, reversal),
            )

            # Tandai invoice/tagihan/penerimaan sebagai batal, tetapi jangan hapus catatan lamanya.
            if invoice:
                connection.execute(
                    "UPDATE invoices SET status = 'VOID' WHERE number = ?", (original_number,)
                )
            elif bill:
                connection.execute(
                    "UPDATE vendor_bills SET status = 'VOID' WHERE number = ?", (original_number,)
                )
            elif receipt:
                connection.execute(
                    "UPDATE receipts SET status = 'VOID' WHERE number = ?", (original_number,)
                )

        # Berikan kembali nomor dokumen yang dibatalkan dan nomor jurnal pembalik yang baru.
        return {"nomor_dokumen": original_number, "nomor_jurnal_pembalik": reversal}
