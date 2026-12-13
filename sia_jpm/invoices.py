import re

from .errors import APIError
from .validation import _amount, _iso_date, _text


# Fungsi untuk membuat invoice dan melihat status pembayarannya.
class InvoiceMixin:
    # Membuat invoice beserta rincian dan jurnalnya; semuanya berhasil disimpan bersama-sama.
    def create_invoice(self, payload):
        # Periksa tanggal invoice dan pastikan batas pembayarannya tidak lebih awal.
        invoice_date = _iso_date(payload.get("tanggal"), "tanggal")
        due_date = _iso_date(payload.get("jatuh_tempo"), "jatuh_tempo")
        if due_date < invoice_date:
            raise APIError("Jatuh tempo tidak boleh sebelum tanggal invoice.")
        customer = _text(payload.get("customer"), "customer")
        raw_lines = payload.get("baris")
        if not isinstance(raw_lines, list) or not raw_lines:
            raise APIError("Invoice harus memiliki minimal satu baris.")

        # Periksa setiap baris, lalu hitung bagian jasa dan talangan.
        lines, jasa, talangan = [], 0, 0
        for index, line in enumerate(raw_lines, 1):
            if not isinstance(line, dict):
                raise APIError(f"Baris invoice ke-{index} tidak valid.")
            line_type = _text(line.get("tipe"), f"Tipe baris ke-{index}").upper()
            if line_type not in ("JASA", "TALANGAN"):
                raise APIError(f"Tipe baris ke-{index} harus JASA atau TALANGAN.")
            amount = _amount(line.get("jumlah"), f"Jumlah baris ke-{index}")
            lines.append((line_type, amount))
            if line_type == "JASA":
                jasa += amount
            else:
                talangan += amount
        total = jasa + talangan
        with self._transaction() as connection:
            # Buat nomor invoice, lalu simpan invoice dan semua baris rinciannya.
            number = self._next_number(connection, "INV", invoice_date[:4])
            connection.execute(
                "INSERT INTO invoices(number, customer, invoice_date, due_date, total, status) "
                "VALUES (?, ?, ?, ?, ?, 'POSTED')",
                (number, customer, invoice_date, due_date, total),
            )
            for line_no, (line_type, amount) in enumerate(lines, 1):
                connection.execute(
                    "INSERT INTO invoice_lines(invoice_number, line_no, line_type, amount) "
                    "VALUES (?, ?, ?, ?)",
                    (number, line_no, line_type, amount),
                )

            # Catat seluruh tagihan sebagai piutang; pisahkan bagian jasa dan talangan.
            journal_lines = [{"akun": "1201", "debit": total, "kredit": 0}]
            if jasa:
                journal_lines.append({"akun": "4101", "debit": 0, "kredit": jasa})
            if talangan:
                journal_lines.append({"akun": "1202", "debit": 0, "kredit": talangan})
            journal_number = self._post_journal(
                connection,
                invoice_date,
                f"Invoice {number} - {customer}",
                journal_lines,
                "INVOICE",
                number,
            )
        # Berikan nomor invoice, nomor jurnal, dan jumlah tagihan kepada halaman web.
        return {
            "nomor": number,
            "nomor_jurnal": journal_number,
            "total": total,
            "status": "belum bayar",
        }

    def list_invoices(self, month):
        # Pastikan bulan yang diminta ditulis seperti 2026-12.
        if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
            raise APIError("Parameter periode harus berformat YYYY-MM.")
        connection = self._connect()
        try:
            # Ambil invoice pada bulan itu dan hitung pembayaran yang sudah diterima.
            invoices = connection.execute(
                "SELECT number, customer, invoice_date, due_date, total, status FROM invoices "
                "WHERE substr(invoice_date, 1, 7) = ? ORDER BY due_date, number",
                (month,),
            ).fetchall()
            result = []
            for invoice in invoices:
                paid = connection.execute(
                    "SELECT COALESCE(SUM(a.amount), 0) AS paid FROM receipt_allocations a "
                    "JOIN receipts r ON r.number = a.receipt_number "
                    "WHERE a.invoice_number = ? AND r.status = 'POSTED'",
                    (invoice["number"],),
                ).fetchone()["paid"]
                paid = int(paid)
                total = int(invoice["total"])
                # Tentukan status invoice dari jumlah yang sudah dibayar.
                if invoice["status"] == "VOID":
                    status = "batal"
                elif paid == 0:
                    status = "belum bayar"
                elif paid >= total:
                    status = "lunas"
                else:
                    status = "bayar sebagian"
                result.append(
                    {
                        "nomor": invoice["number"],
                        "customer": invoice["customer"],
                        "tanggal": invoice["invoice_date"],
                        "jatuh_tempo": invoice["due_date"],
                        "total": total,
                        "terbayar": paid,
                        "sisa": max(total - paid, 0),
                        "status": status,
                    }
                )
            return result
        finally:
            # Tutup sambungan database setelah selesai.
            connection.close()
