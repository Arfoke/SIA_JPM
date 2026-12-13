from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .errors import APIError


# Memastikan kolom teks diisi, lalu merapikan spasi di awal dan akhir.
def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise APIError(f"{label} wajib diisi.")
    return value.strip()


# Memastikan jumlah uang adalah angka bulat lebih dari nol.
def _amount(value, label="jumlah"):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise APIError(f"{label} harus berupa bilangan bulat rupiah lebih dari nol.")
    return value


# Memeriksa tanggal dan menyimpannya dalam bentuk YYYY-MM-DD.
def _iso_date(value, label):
    try:
        return date.fromisoformat(_text(value, label)).isoformat()
    except ValueError:
        raise APIError(f"{label} harus berformat YYYY-MM-DD.") from None


# Mengubah tanggal di file CSV menjadi bentuk YYYY-MM-DD.
def _csv_date(value):
    value = value.strip()
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass
    raise APIError(f"Tanggal CSV tidak valid: {value!r}.")


# Membaca jumlah uang di CSV, menghapus koma ribuan, lalu memastikan nilainya benar.
def _csv_amount(value):
    try:
        amount = Decimal(value.strip().replace(",", ""))
    except (InvalidOperation, AttributeError):
        raise APIError(f"Jumlah CSV tidak valid: {value!r}.") from None
    if amount != amount.to_integral_value() or amount <= 0:
        raise APIError("Jumlah CSV harus positif dan tanpa pecahan rupiah.")
    return int(amount)
