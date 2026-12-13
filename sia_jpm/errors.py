# Kesalahan yang pesannya aman dan berguna untuk ditampilkan kepada pengguna.
class APIError(Exception):
    def __init__(self, message, status=400):
        # Simpan pesan kesalahan dan angka status yang dikirim server.
        super().__init__(message)
        self.status = status
