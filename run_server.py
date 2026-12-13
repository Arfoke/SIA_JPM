from wsgiref.simple_server import make_server

from sia_jpm import Ledger, SIAApplication


# Jalankan bagian ini hanya jika file ini yang dibuka untuk memulai aplikasi.
if __name__ == "__main__":
    # Siapkan aplikasi dan buka alamat lokal pada port 8000.
    application = SIAApplication(Ledger())
    with make_server("127.0.0.1", 8000, application) as server:
        print("SIA JPM aktif di http://127.0.0.1:8000")
        # Tetap jalankan server agar browser bisa memakai aplikasi.
        server.serve_forever()
