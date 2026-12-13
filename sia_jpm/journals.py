import re

from .errors import APIError
from .validation import _iso_date, _text


# Fungsi untuk menyimpan jurnal manual dan menampilkan jurnal per bulan.
class JournalMixin:
    # Periksa tanggal dan keterangan, lalu simpan jurnal jika debit dan kredit seimbang.
    def create_journal(self, payload):
        entry_date = _iso_date(payload.get("tanggal"), "tanggal")
        description = _text(payload.get("keterangan"), "keterangan")
        with self._transaction() as connection:
            number = self._post_journal(
                connection, entry_date, description, payload.get("baris"), "MANUAL"
            )
        return {"nomor": number}

    # Tampilkan jurnal di bulan yang dipilih, termasuk rincian debit dan kredit.
    def list_journals(self, month):
        if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
            raise APIError("Parameter periode harus berformat YYYY-MM.")
        connection = self._connect()
        try:
            # Ambil daftar jurnal, lalu ambil baris akun untuk setiap jurnal.
            journals = connection.execute(
                "SELECT number, entry_date, description FROM journals "
                "WHERE substr(entry_date, 1, 7) = ? ORDER BY number",
                (month,),
            ).fetchall()
            result = []
            for journal in journals:
                lines = connection.execute(
                    "SELECT account_code AS akun, debit, credit AS kredit FROM journal_lines "
                    "WHERE journal_number = ? ORDER BY line_no",
                    (journal["number"],),
                ).fetchall()
                result.append(
                    {
                        "nomor": journal["number"],
                        "tanggal": journal["entry_date"],
                        "keterangan": journal["description"],
                        "baris": [dict(line) for line in lines],
                    }
                )
            return result
        finally:
            # Tutup sambungan database setelah selesai membaca data.
            connection.close()
