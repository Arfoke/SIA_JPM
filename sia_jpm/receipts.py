from .errors import APIError
from .validation import _amount, _iso_date, _text


# Fungsi untuk mencatat uang dari customer dan mengenali uang yang sebelumnya belum diketahui pemiliknya.
class ReceiptMixin:
    # Catat uang masuk, buat jurnal, dan cocokkan uang itu dengan tagihan jika bisa.
    def _record_receipt(
        self, connection, receipt_date, amount, customer=None, invoice_number=None, suspense=False
        ):
        # Buat nomor penerimaan berdasarkan tahun uang diterima.
        year = receipt_date[:4]
        receipt_number = self._next_number(connection, "RCV", year)
        applied = 0
        selected_invoice = invoice_number
        # Jika hanya nama customer diisi, pilih tagihan yang paling dulu harus dibayar.
        if not suspense and invoice_number is None and customer:
            oldest = self._oldest_invoice(connection, customer)
            selected_invoice = oldest["number"] if oldest else None
        if selected_invoice:
            # Periksa sisa tagihan dan tolak pembayaran yang terlalu besar untuk tagihan terpilih.
            outstanding = self._outstanding(connection, selected_invoice)
            if outstanding <= 0:
                raise APIError(f"Invoice {selected_invoice} sudah lunas.", 409)
            if invoice_number and amount > outstanding:
                raise APIError(
                    f"Pembayaran {amount} melebihi sisa invoice {selected_invoice} sebesar {outstanding}.",
                    409,
                )
            applied = min(amount, outstanding)
        advance = amount - applied
        # Siapkan catatan jurnal, tergantung apakah pemilik uang sudah diketahui.
        if suspense:
            journal_lines = [
                {"akun": "1102", "debit": amount, "kredit": 0},
                {"akun": "2105", "debit": 0, "kredit": amount},
            ]
        else:
            journal_lines = [{"akun": "1102", "debit": amount, "kredit": 0}]
            if applied:
                journal_lines.append({"akun": "1201", "debit": 0, "kredit": applied})
            if advance:
                journal_lines.append({"akun": "2103", "debit": 0, "kredit": advance})
        # Simpan catatan uang dan jurnalnya bersama-sama agar tidak ada yang tersimpan sebagian.
        journal_number = self._post_journal(
            connection,
            receipt_date,
            f"Penerimaan {receipt_number}",
            journal_lines,
            "RECEIPT",
            receipt_number,
        )
        connection.execute(
            "INSERT INTO receipts(number, receipt_date, customer, invoice_number, amount, status, journal_number) "
            "VALUES (?, ?, ?, ?, ?, 'POSTED', ?)",
            (receipt_number, receipt_date, customer, selected_invoice, amount, journal_number),
        )
        if applied:
            connection.execute(
                "INSERT INTO receipt_allocations(receipt_number, invoice_number, amount) "
                "VALUES (?, ?, ?)",
                (receipt_number, selected_invoice, applied),
            )
        # Kembalikan jumlah yang membayar tagihan dan jumlah yang menjadi uang muka.
        return {"nomor": receipt_number, "nomor_jurnal": journal_number, "dialokasikan": applied, "uang_muka": advance}

    # Periksa tanggal dan jumlah uang, lalu catat penerimaannya.
    def create_receipt(self, payload):
        receipt_date = _iso_date(payload.get("tanggal"), "tanggal")
        amount = _amount(payload.get("jumlah"))
        invoice_number = payload.get("nomor_invoice") or payload.get("invoice")
        customer = payload.get("customer")
        if invoice_number is not None:
            invoice_number = _text(invoice_number, "nomor_invoice")
        if customer is not None:
            customer = _text(customer, "customer")
        if not invoice_number and not customer:
            raise APIError("Isi nomor_invoice atau customer.")
        with self._transaction() as connection:
            result = self._record_receipt(
                connection, receipt_date, amount, customer, invoice_number
            )
        return result

    # Setelah pemilik uang diketahui, pindahkan catatannya ke customer dan tagihan yang benar.
    def reclassify_receipt(self, payload):
        receipt_number = _text(payload.get("nomor_penerimaan"), "nomor_penerimaan")
        customer = _text(payload.get("customer"), "customer")
        receipt_date = _iso_date(payload.get("tanggal"), "tanggal")
        invoice_number = payload.get("nomor_invoice") or payload.get("invoice")
        with self._transaction() as connection:
            # Cari penerimaan yang masih berlaku dan cegah dua proses mengubahnya bersamaan.
            receipt = connection.execute(
                "SELECT * FROM receipts WHERE number = ? AND status = 'POSTED'"
                + self.database.for_update(),
                (receipt_number,),
            ).fetchone()
            if receipt is None:
                raise APIError(f"Penerimaan {receipt_number} tidak ditemukan atau sudah batal.", 404)
            if receipt["reclass_journal"]:
                raise APIError("Penerimaan ini sudah direklasifikasi.", 409)
            if receipt["invoice_number"] or receipt["customer"]:
                raise APIError("Hanya uang masuk belum dikenal yang dapat direklasifikasi.")
            # Jika nomor tagihan diisi, pastikan tagihan itu ada dan milik customer tersebut.
            if invoice_number:
                invoice_number = _text(invoice_number, "nomor_invoice")
                invoice = connection.execute(
                    "SELECT customer FROM invoices WHERE number = ? AND status = 'POSTED'",
                    (invoice_number,),
                ).fetchone()
                if invoice is None:
                    raise APIError(f"Invoice {invoice_number} tidak ditemukan.", 404)
                if invoice["customer"] != customer:
                    raise APIError("Customer tidak sesuai dengan customer pada invoice.")
            else:
                # Tanpa nomor tagihan, pilih tagihan customer yang paling dulu jatuh tempo.
                oldest = self._oldest_invoice(connection, customer)
                invoice_number = oldest["number"] if oldest else None
            applied = 0
            if invoice_number:
                outstanding = self._outstanding(connection, invoice_number)
                applied = min(receipt["amount"], outstanding)
            advance = receipt["amount"] - applied
            # Pindahkan nilai dari "uang belum dikenal" ke pembayaran tagihan atau uang muka.
            lines = [{"akun": "2105", "debit": receipt["amount"], "kredit": 0}]
            if applied:
                lines.append({"akun": "1201", "debit": 0, "kredit": applied})
            if advance:
                lines.append({"akun": "2103", "debit": 0, "kredit": advance})
            journal_number = self._post_journal(
                connection,
                receipt_date,
                f"Reklasifikasi penerimaan {receipt_number}",
                lines,
                "RECLASS",
                receipt_number,
            )
            if applied:
                connection.execute(
                    "INSERT INTO receipt_allocations(receipt_number, invoice_number, amount) "
                    "VALUES (?, ?, ?)",
                    (receipt_number, invoice_number, applied),
                )
            connection.execute(
                "UPDATE receipts SET customer = ?, invoice_number = ?, reclass_journal = ? "
                "WHERE number = ?",
                (customer, invoice_number, journal_number, receipt_number),
            )
        # Beri tahu halaman web berapa yang membayar tagihan dan berapa yang menjadi uang muka.
        return {"nomor_jurnal": journal_number, "dialokasikan": applied, "uang_muka": advance}
