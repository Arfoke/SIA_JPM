from .bank_import import BankImportMixin
from .core import LedgerCore
from .documents import DocumentMixin
from .invoices import InvoiceMixin
from .journals import JournalMixin
from .receipts import ReceiptMixin
from .reports import ReportMixin
from .vendor_bills import VendorBillMixin


# Menggabungkan fitur-fitur kecil menjadi satu objek layanan akuntansi (Ledger).
# Mixin memisahkan kode per topik; LedgerCore menyediakan fungsi umum untuk semuanya.
class Ledger(
    JournalMixin,
    InvoiceMixin,
    ReceiptMixin,
    VendorBillMixin,
    BankImportMixin,
    DocumentMixin,
    ReportMixin,
    LedgerCore,
):
    """Accounting operations composed from small, topic-specific services."""
