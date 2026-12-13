import json
import logging
import re
from email import policy
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import parse_qs

from .database import DB_INTEGRITY_ERRORS
from .errors import APIError
from .ledger import Ledger


# Penghubung antara halaman web di browser dan proses di server.
class SIAApplication:
    # Daftar alamat halaman, CSS, dan JavaScript beserta file yang harus dikirim.
    static_files = {
        "/": ("index.html", "text/html; charset=utf-8"),
        "/static/styles.css": ("styles.css", "text/css; charset=utf-8"),
        "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    }

    def __init__(self, ledger=None):
        # Simpan layanan data. Saat tes, layanan bisa diberikan dari luar.
        self._ledger = ledger

    @property
    def ledger(self):
        if self._ledger is None:
            self._ledger = Ledger()
        return self._ledger

    @staticmethod
    # Ubah hasil menjadi JSON supaya browser bisa membacanya.
    def _response(start_response, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        status_text = {
            200: "OK",
            201: "Created",
            400: "Bad Request",
            404: "Not Found",
            409: "Conflict",
            500: "Internal Server Error",
        }.get(status, "Error")
        start_response(
            f"{status} {status_text}",
            [("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(body)))],
        )
        return [body]

    @staticmethod
    # Baca file halaman, gaya, atau JavaScript dan kirim ke browser.
    def _static_response(start_response, filename, content_type):
        path = Path(__file__).resolve().parent.parent / "web" / filename
        if not path.is_file():
            return SIAApplication._response(start_response, 404, {"error": "Aset frontend tidak ditemukan."})
        body = path.read_bytes()
        start_response(
            "200 OK",
            [
                ("Content-Type", content_type),
                ("Content-Length", str(len(body))),
                ("Cache-Control", "no-cache"),
            ],
        )
        return [body]

    @staticmethod
    # Baca data JSON yang dikirim browser dan pastikan ukurannya tidak terlalu besar.
    def _json_body(environ):
        try:
            length = int(environ.get("CONTENT_LENGTH") or "0")
            if length > 10 * 1024 * 1024:
                raise APIError("Ukuran request melebihi 10 MB.", 400)
            raw = environ["wsgi.input"].read(length)
            value = json.loads(raw.decode("utf-8"))
            if not isinstance(value, dict):
                raise APIError("Body JSON harus berupa object.")
            return value
        except (ValueError, UnicodeDecodeError):
            raise APIError("Body harus berupa JSON UTF-8 yang valid.") from None

    @staticmethod
    # Ambil file yang dikirim dari formulir upload.
    def _file_body(environ):
        length = int(environ.get("CONTENT_LENGTH") or "0")
        if length > 10 * 1024 * 1024:
            raise APIError("Ukuran file melebihi 10 MB.")
        raw = environ["wsgi.input"].read(length)
        headers = (
            f"Content-Type: {environ.get('CONTENT_TYPE', '')}\r\n"
            "MIME-Version: 1.0\r\n\r\n"
        ).encode("ascii") + raw
        message = BytesParser(policy=policy.default).parsebytes(headers)
        if not message.is_multipart():
            raise APIError("Upload harus menggunakan multipart/form-data.")
        for part in message.iter_parts():
            if part.get_content_disposition() == "form-data" and part.get_param(
                "name", header="content-disposition"
            ) == "file":
                return part.get_payload(decode=True) or b""
        raise APIError("Field file tidak ditemukan pada upload.")

    def __call__(self, environ, start_response):
        # Baca jenis permintaan dan alamat yang diminta browser.
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "")
        try:
            # Jika browser meminta halaman atau file tampilannya, kirim file tersebut.
            if method == "GET" and path in self.static_files:
                filename, content_type = self.static_files[path]
                return self._static_response(start_response, filename, content_type)
            # Alamat API berikut menerima data baru atau mengirim data jurnal dan invoice.
            if method == "POST" and path == "/api/jurnal":
                return self._response(start_response, 201, self.ledger.create_journal(self._json_body(environ)))
            if method == "GET" and path == "/api/jurnal":
                query = parse_qs(environ.get("QUERY_STRING", ""))
                return self._response(start_response, 200, self.ledger.list_journals((query.get("periode") or [""])[0]))
            if method == "POST" and path == "/api/invoice":
                return self._response(start_response, 201, self.ledger.create_invoice(self._json_body(environ)))
            if method == "GET" and path == "/api/invoice":
                query = parse_qs(environ.get("QUERY_STRING", ""))
                period = (query.get("periode") or [""])[0]
                return self._response(start_response, 200, self.ledger.list_invoices(period))
            if method == "POST" and path == "/api/penerimaan":
                return self._response(start_response, 201, self.ledger.create_receipt(self._json_body(environ)))
            if method == "POST" and path == "/api/penerimaan/reklasifikasi":
                return self._response(start_response, 201, self.ledger.reclassify_receipt(self._json_body(environ)))
            if method == "POST" and path == "/api/biaya-vendor":
                return self._response(start_response, 201, self.ledger.create_vendor_bill(self._json_body(environ)))
            if method == "POST" and path == "/api/mutasi/upload":
                return self._response(start_response, 201, self.ledger.upload_bank_csv(self._file_body(environ)))
            if method == "POST" and path == "/api/void":
                return self._response(start_response, 201, self.ledger.void_document(self._json_body(environ)))
            match = re.fullmatch(r"/api/periode/(\d{4}-\d{2})/tutup", path)
            if method == "POST" and match:
                return self._response(start_response, 200, self.ledger.close_period(match.group(1)))
            match = re.fullmatch(r"/api/neraca-saldo/(\d{4}-\d{2})", path)
            if method == "GET" and match:
                return self._response(start_response, 200, self.ledger.trial_balance(match.group(1)))
            match = re.fullmatch(r"/api/rekonsiliasi/(\d{4}-\d{2})", path)
            if method == "GET" and match:
                return self._response(start_response, 200, self.ledger.reconcile(match.group(1)))
            # Tampilkan pesan jika alamat yang diminta tidak tersedia.
            return self._response(start_response, 404, {"error": "Endpoint tidak ditemukan."})
        # Kirim pesan yang jelas jika data yang dimasukkan tidak sesuai aturan.
        except APIError as error:
            return self._response(start_response, error.status, {"error": str(error)})
        # Beri tahu pengguna jika data bertabrakan dengan data yang sudah tersimpan.
        except DB_INTEGRITY_ERRORS as error:
            return self._response(start_response, 409, {"error": f"Data bertentangan dengan aturan: {error}."})
        except Exception:
            # Simpan rincian kesalahan di server, tetapi tampilkan pesan umum ke pengguna.
            logging.exception("Unhandled SIA JPM request error")
            return self._response(start_response, 500, {"error": "Terjadi kesalahan internal."})


# Aplikasi utama yang dijalankan oleh server.
application = SIAApplication()
