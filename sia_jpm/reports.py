from datetime import date, datetime, timezone
import re

from .errors import APIError


# Fungsi untuk membuat laporan, memeriksa saldo, dan menutup bulan pembukuan.
class ReportMixin:
    # Tutup bulan yang dipilih supaya transaksi baru tidak bisa dimasukkan ke bulan itu.
    def close_period(self, month):
        if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
            raise APIError("Bulan harus berformat YYYY-MM.")
        try:
            date.fromisoformat(month + "-01")
        except ValueError:
            raise APIError("Bulan tidak valid.") from None
        with self._transaction() as connection:
            # Buat catatan bulan jika belum ada, lalu periksa apakah bulan itu sudah ditutup.
            connection.execute(
                self.database.ignore_insert(
                    "periods", ("month", "is_closed", "closed_at")
                ),
                (month, 0, None),
            )
            period = connection.execute(
                "SELECT is_closed FROM periods WHERE month = ?"
                + self.database.for_update(),
                (month,),
            ).fetchone()
            if period["is_closed"]:
                raise APIError(f"Periode {month} sudah ditutup.", 409)
            # Simpan tanda bahwa bulan sudah ditutup dan waktu penutupannya.
            connection.execute(
                "UPDATE periods SET is_closed = 1, closed_at = ? WHERE month = ?",
                (datetime.now(timezone.utc).isoformat(timespec="seconds"), month),
            )
        return {"periode": month, "status": "DITUTUP"}

    # Buat laporan saldo setiap akun dan jumlah pergerakan debit/kreditnya.
    def trial_balance(self, month):
        if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
            raise APIError("Bulan harus berformat YYYY-MM.")
        connection = self._connect()
        try:
            # Tetap tampilkan akun walaupun belum ada transaksi pada bulan yang dipilih.
            rows = connection.execute(
                "SELECT a.code, a.name, COALESCE(b.debit, 0) AS movement_debit, "
                "COALESCE(b.credit, 0) AS movement_credit FROM accounts a "
                "LEFT JOIN monthly_balances b ON b.account_code = a.code AND b.month = ? "
                "ORDER BY a.code",
                (month,),
            ).fetchall()
            accounts = []
            for row in rows:
                # Bandingkan debit dengan kredit untuk tahu saldo berada di sisi mana.
                net = row["movement_debit"] - row["movement_credit"]
                accounts.append(
                    {
                        "code": row["code"],
                        "name": row["name"],
                        "debit": max(net, 0),
                        "kredit": max(-net, 0),
                        "mutasi_debit": row["movement_debit"],
                        "mutasi_kredit": row["movement_credit"],
                    }
                )
            return {
                "periode": month,
                "akun": accounts,
                "total_debit": sum(row["debit"] for row in accounts),
                "total_kredit": sum(row["kredit"] for row in accounts),
            }
        finally:
            # Tutup sambungan database setelah laporan selesai.
            connection.close()

    # Periksa apakah saldo ringkasan sama dengan jumlah pada semua baris jurnal.
    def reconcile(self, month):
        if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
            raise APIError("Bulan harus berformat YYYY-MM.")
        connection = self._connect()
        try:
            # Bandingkan saldo yang disimpan dengan hasil hitung ulang dari jurnal.
            rows = connection.execute(
                "SELECT a.code, a.name, COALESCE(b.debit, 0) AS summary_debit, "
                "COALESCE(b.credit, 0) AS summary_credit, "
                "COALESCE(SUM(jl.debit), 0) AS detail_debit, "
                "COALESCE(SUM(jl.credit), 0) AS detail_credit "
                "FROM accounts a LEFT JOIN monthly_balances b "
                "ON b.account_code = a.code AND b.month = ? "
                "LEFT JOIN journals j ON substr(j.entry_date, 1, 7) = ? "
                "LEFT JOIN journal_lines jl ON jl.journal_number = j.number "
                "AND jl.account_code = a.code "
                "GROUP BY a.code, a.name, b.debit, b.credit ORDER BY a.code",
                (month, month),
            ).fetchall()
            mismatches = [
                {
                    "akun": row["code"],
                    "nama": row["name"],
                    "saldo_debit": row["summary_debit"],
                    "detail_debit": row["detail_debit"],
                    "saldo_kredit": row["summary_credit"],
                    "detail_kredit": row["detail_credit"],
                }
                for row in rows
                if row["summary_debit"] != row["detail_debit"]
                or row["summary_credit"] != row["detail_credit"]
            ]
            # Jika tidak ditemukan selisih, saldo ringkasan berarti cocok.
            return {"periode": month, "cocok": not mismatches, "selisih": mismatches}
        finally:
            # Tutup sambungan database setelah pemeriksaan selesai.
            connection.close()
