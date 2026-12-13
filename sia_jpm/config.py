import os


# Membaca alamat dan akun MySQL dari pengaturan komputer, bukan menulis password di sini.
class MySQLConfig:
    def __init__(self):
        # Pakai nilai contoh ini jika pengaturan khusus belum diberikan.
        self.host = os.environ.get("MYSQL_HOST", "127.0.0.1")
        self.port = int(os.environ.get("MYSQL_PORT", "3306"))
        self.user = os.environ.get("MYSQL_USER", "root")
        self.password = os.environ.get("MYSQL_PASSWORD", "")
        self.database = os.environ.get("MYSQL_DATABASE", "jawa_pratama")
        # Aktifkan TLS untuk database online yang mewajibkan koneksi terenkripsi.
        self.ssl = os.environ.get("MYSQL_SSL", "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
