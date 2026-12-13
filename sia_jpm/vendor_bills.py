from .errors import APIError
from .validation import _amount, _iso_date, _text


# Kumpulan fungsi untuk mencatat tagihan vendor dan membaginya ke DO.
class VendorBillMixin:
    # Menerima tagihan, menghitung bagian tiap DO, lalu menyimpan tagihan dan jurnal.
    def create_vendor_bill(self, payload):
        # Ambil tanggal, nama vendor, dan jumlah. Periksa juga apakah isinya benar.
        bill_date = _iso_date(payload.get("tanggal"), "tanggal")
        vendor = _text(payload.get("vendor"), "vendor")
        total = _amount(payload.get("jumlah"), "jumlah tagihan")

        # Daftar "do" berisi nomor Delivery Order dan bobot pembagian biayanya.
        # Contoh: [{"do_id": "DO-001", "bobot": 1}, {"do_id": "DO-002", "bobot": 2}]
        dos = payload.get("do")
        if not isinstance(dos, list) or not dos:
            raise APIError("Tagihan harus dialokasikan minimal ke satu DO.")
        if total < len(dos):
            raise APIError("Jumlah tagihan harus cukup agar setiap DO mendapat rupiah bulat positif.")

        # Periksa tiap DO dan simpan nomornya bersama bobotnya.
        weights = []
        for index, item in enumerate(dos, 1):
            if not isinstance(item, dict):
                raise APIError(f"DO ke-{index} tidak valid.")
            do_id = _text(item.get("do_id"), f"do_id ke-{index}")
            weight = _amount(item.get("bobot"), f"Bobot DO ke-{index}")
            # Satu DO tidak boleh dimasukkan dua kali dalam tagihan yang sama.
            if any(existing[0] == do_id for existing in weights):
                raise APIError(f"DO {do_id} tercantum lebih dari sekali.")
            weights.append((do_id, weight))

        # Jumlahkan bobot. Jumlah ini dipakai untuk menghitung bagian setiap DO.
        weight_total = sum(weight for _, weight in weights)

        # Hitung bagian awal setiap DO dari bobotnya.
        # Contoh: tagihan Rp10 dengan bobot 1 dan 2 memberi bagian awal Rp3 dan Rp6.
        allocations = [
            [do_id, (total * weight) // weight_total, (total * weight) % weight_total]
            for do_id, weight in weights
        ]

        # Cari rupiah yang belum terbagi setelah bagian awal semua DO dijumlahkan.
        remainder = total - sum(item[1] for item in allocations)
        # Aturan perusahaan: semua rupiah yang tersisa diberikan ke DO pertama di daftar.
        # Contoh Rp10 berbobot 1:2 -> porsi awal Rp3 dan Rp6, sisa Rp1;
        # hasil akhirnya DO pertama Rp4 dan DO kedua Rp6.
        allocations[0][1] += remainder

        # Pastikan setiap DO mendapat setidaknya Rp1.
        if any(amount == 0 for _, amount, _ in allocations):
            raise APIError("Pembagian menghasilkan nol rupiah untuk salah satu DO; ubah bobot atau jumlah.")

        # Simpan semua data bersama-sama. Jika ada yang gagal, batalkan semuanya.
        with self._transaction() as connection:
            # Buat nomor tagihan vendor secara otomatis.
            bill_number = self._next_number(connection, "BILL", bill_date[:4])

            # Catat biaya tiap DO ke akun 5101 (Biaya Pokok) pada sisi debit.
            journal_lines = [
                {"akun": "5101", "debit": amount, "kredit": 0}
                for _, amount, _ in allocations
                if amount
            ]

            # Catat total yang masih harus dibayar ke vendor di akun 2101.
            journal_lines.append({"akun": "2101", "debit": 0, "kredit": total})

            # Buat jurnal. Sistem juga memastikan jumlah debit dan kredit sama.
            journal_number = self._post_journal(
                connection,
                bill_date,
                f"Tagihan vendor {bill_number} - {vendor}",
                journal_lines,
                "VENDOR_BILL",
                bill_number,
            )

            # Simpan nomor, vendor, tanggal, jumlah, dan jurnal tagihan.
            connection.execute(
                "INSERT INTO vendor_bills(number, vendor, bill_date, total, status, journal_number) "
                "VALUES (?, ?, ?, ?, 'POSTED', ?)",
                (bill_number, vendor, bill_date, total, journal_number),
            )

            # Simpan jumlah biaya yang menjadi bagian setiap DO.
            connection.executemany(
                "INSERT INTO vendor_bill_dos(bill_number, delivery_order, amount) VALUES (?, ?, ?)",
                [(bill_number, do_id, amount) for do_id, amount, _ in allocations],
            )

        # Kirim nomor tagihan, nomor jurnal, dan jumlah untuk tiap DO kembali ke halaman web.
        return {
            "nomor": bill_number,
            "nomor_jurnal": journal_number,
            "alokasi": [{"do_id": do_id, "jumlah": amount} for do_id, amount, _ in allocations],
        }
