import re


# Daftar kode dan nama akun yang dipakai aplikasi.
# Angka 0 berarti judul kelompok akun; angka 1 berarti akun yang boleh dipakai mencatat transaksi.
ACCOUNTS = {
    "1000": ("ASET", 0),
    "1102": ("Bank BCA", 1),
    "1201": ("Piutang Usaha", 1),
    "1202": ("Piutang Talangan", 1),
    "2000": ("KEWAJIBAN", 0),
    "2101": ("Hutang Usaha", 1),
    "2103": ("Uang Muka Customer", 1),
    "2105": ("Uang Masuk Belum Dikenal", 1),
    "3101": ("Modal", 1),
    "4101": ("Pendapatan Jasa", 1),
    "5101": ("Biaya Pokok", 1),
}

# Aturan untuk menemukan nomor invoice di keterangan mutasi, contohnya INV/2026/0001.
INVOICE_PATTERN = re.compile(r"\bINV/\d{4}/\d{4,}\b", re.IGNORECASE)
