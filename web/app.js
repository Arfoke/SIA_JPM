// Akun yang bisa dipilih saat membuat jurnal manual.
const accountOptions = [
  ["1102", "Bank BCA"],
  ["1201", "Piutang Usaha"],
  ["1202", "Piutang Talangan"],
  ["2101", "Hutang Usaha"],
  ["2103", "Uang Muka Customer"],
  ["2105", "Uang Masuk Belum Dikenal"],
  ["3101", "Modal"],
  ["4101", "Pendapatan Jasa"],
  ["5101", "Biaya Pokok"],
];

// Judul dan keterangan halaman yang dipakai saat pengguna berpindah menu.
const pageDetails = {
  dashboard: ["Ringkasan", "Pantau aktivitas akuntansi dan saldo periode."],
  jurnal: ["Jurnal", "Catat jurnal manual dan lihat jurnal pada periode terpilih."],
  invoice: ["Invoice", "Buat invoice dan pantau status pembayarannya."],
  penerimaan: ["Penerimaan", "Catat pembayaran customer dan alokasinya."],
  vendor: ["Biaya vendor", "Bagi tagihan vendor ke beberapa Delivery Order."],
  mutasi: ["Upload mutasi", "Impor mutasi bank tanpa mencatat file yang sama dua kali."],
  laporan: ["Laporan & periode", "Periksa saldo, rekonsiliasi, dan tutup atau batalkan dokumen."],
};

// Format angka rupiah Indonesia untuk semua nilai uang di tampilan.
const currency = new Intl.NumberFormat("id-ID", {
  style: "currency",
  currency: "IDR",
  maximumFractionDigits: 0,
});

// Fungsi kecil untuk mencari bagian halaman dengan nama id-nya.
const byId = (id) => document.getElementById(id);
// Ambil periode bulan yang dipilih pada bagian atas halaman.
const activePeriod = () => byId("period").value;
// Ambil tanggal hari ini dari komputer, lalu susun dalam bentuk tahun-bulan-hari.
const today = () => {
  const date = new Date();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${date.getFullYear()}-${month}-${day}`;
};

// Ubah karakter khusus agar teks dari pengguna tidak merusak tampilan halaman.
function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({
    "&": "&amp;",
    "<": "&lt;",
    ">": "&gt;",
    '"': "&quot;",
    "'": "&#39;",
  })[character]);
}

// Ubah nilai angka menjadi format rupiah untuk tampilan.
function money(value) {
  return currency.format(Number(value) || 0);
}

// Tampilkan notifikasi sukses atau error sementara selama enam detik.
function showMessage(message, isError = false) {
  const toast = byId("toast");
  toast.textContent = message;
  toast.classList.toggle("error", isError);
  toast.hidden = false;
  window.clearTimeout(showMessage.timer);
  showMessage.timer = window.setTimeout(() => {
    toast.hidden = true;
  }, 6000);
}

// Kirim data ke server, baca jawabannya, lalu tampilkan pesan jika server menolak.
async function request(url, options = {}) {
  const response = await fetch(url, options);
  const result = await response.json();
  if (!response.ok) {
    throw new Error(result.error || `Permintaan gagal (${response.status}).`);
  }
  return result;
}

// Kumpulkan isi formulir menjadi pasangan nama kolom dan nilainya.
function formDataObject(form) {
  return Object.fromEntries(new FormData(form).entries());
}

// Buat satu baris tabel berisi pesan ketika daftar data kosong.
function emptyRow(columns, message = "Belum ada data pada periode ini.") {
  return `<tr><td class="empty-row" colspan="${columns}">${escapeHtml(message)}</td></tr>`;
}

// Tampilkan status sebagai label kecil dengan warna yang sesuai.
function statusPill(status) {
  const css = `status-${status.replaceAll(" ", "-")}`;
  return `<span class="status-pill ${escapeHtml(css)}">${escapeHtml(status)}</span>`;
}

// Isi tabel dari daftar data atau tampilkan baris kosong bila belum ada isi.
function setRows(elementId, rows, columns, render) {
  const target = byId(elementId);
  target.innerHTML = rows.length ? rows.map(render).join("") : emptyRow(columns);
}

// Hitung dan tampilkan jumlah jurnal, invoice belum lunas, sisa piutang, dan saldo bank.
function setSummaryCards(journals, invoices, balance, reconciliation) {
  const openInvoices = invoices.filter((invoice) => !["lunas", "batal"].includes(invoice.status));
  const outstanding = openInvoices.reduce((sum, invoice) => sum + Number(invoice.sisa), 0);
  const bank = balance.akun.find((account) => account.code === "1102");
  const bankNet = bank ? Number(bank.debit) - Number(bank.kredit) : 0;
  const cards = [
    ["Jurnal periode ini", journals.length, "Jumlah jurnal tercatat", "accent-blue"],
    ["Invoice belum lunas", openInvoices.length, "Belum bayar atau bayar sebagian", "accent-orange"],
    ["Sisa piutang invoice", money(outstanding), "Dihitung dari alokasi aktif", "accent-green"],
    ["Saldo bersih Bank BCA", money(bankNet), reconciliation.cocok ? "Rekonsiliasi sesuai" : "Periksa selisih laporan", "accent-purple"],
  ];
  byId("summary-cards").innerHTML = cards.map(([label, value, note, accent]) => `
    <article class="summary-card ${accent}">
      <div class="card-label">${escapeHtml(label)}</div>
      <div class="card-value">${escapeHtml(value)}</div>
      <div class="card-note">${escapeHtml(note)}</div>
    </article>
  `).join("");
}

// Tampilkan saldo akun; laporan lengkap juga memperlihatkan jumlah debit dan kredit.
function renderBalance(targetId, accounts, detailed = false) {
  const columns = detailed ? 6 : 4;
  setRows(targetId, accounts, columns, (account) => `
    <tr>
      <td class="code-cell">${escapeHtml(account.code)}</td>
      <td>${escapeHtml(account.name)}</td>
      <td class="numeric">${money(account.debit)}</td>
      <td class="numeric">${money(account.kredit)}</td>
      ${detailed ? `<td class="numeric">${money(account.mutasi_debit)}</td><td class="numeric">${money(account.mutasi_kredit)}</td>` : ""}
    </tr>
  `);
}

// Tampilkan daftar jurnal dan jumlah debit tiap jurnal.
function renderJournals(targetId, journals) {
  setRows(targetId, journals, 4, (journal) => {
    const total = journal.baris.reduce((sum, line) => sum + Number(line.debit), 0);
    return `<tr>
      <td class="code-cell">${escapeHtml(journal.nomor)}</td>
      <td>${escapeHtml(journal.tanggal)}</td>
      <td>${escapeHtml(journal.keterangan)}</td>
      <td class="numeric">${money(total)}</td>
    </tr>`;
  });
}

// Gambar daftar invoice dan status pelunasannya.
function renderInvoices(targetId, invoices) {
  setRows(targetId, invoices, 6, (invoice) => `
    <tr>
      <td class="code-cell">${escapeHtml(invoice.nomor)}</td>
      <td>${escapeHtml(invoice.customer)}</td>
      <td>${escapeHtml(invoice.jatuh_tempo)}</td>
      <td class="numeric">${money(invoice.total)}</td>
      <td class="numeric">${money(invoice.sisa)}</td>
      <td>${statusPill(invoice.status)}</td>
    </tr>
  `);
}

// Beri tahu apakah saldo ringkasan sama dengan jumlah pada jurnal.
function renderReconciliation(result) {
  const status = byId("reconciliation-status");
  const details = byId("reconciliation-details");
  status.classList.toggle("mismatch", !result.cocok);
  status.textContent = result.cocok
    ? "✓ Saldo ringkasan cocok dengan detail"
    : `! Ditemukan ${result.selisih.length} akun yang tidak cocok`;
  details.innerHTML = result.selisih.length
    ? result.selisih.map((row) => `<div class="reconciliation-detail">${escapeHtml(row.akun)} — ${escapeHtml(row.nama)}</div>`).join("")
    : "";
}

// Ambil empat jenis data dashboard dari server, lalu perbarui tampilan.
async function refreshDashboard() {
  const period = activePeriod();
  if (!period) return;
  const [journals, invoices, balance, reconciliation] = await Promise.all([
    request(`/api/jurnal?periode=${encodeURIComponent(period)}`),
    request(`/api/invoice?periode=${encodeURIComponent(period)}`),
    request(`/api/neraca-saldo/${encodeURIComponent(period)}`),
    request(`/api/rekonsiliasi/${encodeURIComponent(period)}`),
  ]);
  setSummaryCards(journals, invoices, balance, reconciliation);
  byId("balance-period").textContent = period;
  renderBalance("dashboard-balance", balance.akun);
  renderBalance("report-balance", balance.akun, true);
  renderJournals("dashboard-journals", journals.slice(-8).reverse());
  renderJournals("journal-list", journals.slice().reverse());
  renderInvoices("invoice-list", invoices);
  renderReconciliation(reconciliation);
}

// Tambahkan satu baris akun debit/kredit ke formulir jurnal.
function addJournalLine() {
  const row = document.createElement("tr");
  row.innerHTML = `
    <td><select data-account required><option value="">Pilih akun</option>${accountOptions.map(([code, name]) => `<option value="${code}">${code} — ${name}</option>`).join("")}</select></td>
    <td><input data-debit type="number" min="0" step="1" inputmode="numeric" placeholder="0" aria-label="Debit"></td>
    <td><input data-credit type="number" min="0" step="1" inputmode="numeric" placeholder="0" aria-label="Kredit"></td>
    <td><button class="icon-button" type="button" aria-label="Hapus baris">×</button></td>
  `;
  row.querySelector(".icon-button").addEventListener("click", () => {
    // Jurnal harus memiliki sedikitnya dua baris, jadi jangan izinkan menghapus baris terakhir.
    if (byId("journal-lines").children.length <= 2) {
      showMessage("Jurnal harus memiliki minimal dua baris.", true);
      return;
    }
    row.remove();
    updateJournalTotals();
  });
  row.addEventListener("input", updateJournalTotals);
  byId("journal-lines").append(row);
}

// Jumlahkan input debit dan kredit agar pengguna bisa melihat keseimbangannya sebelum menyimpan.
function updateJournalTotals() {
  const debit = [...document.querySelectorAll("[data-debit]")].reduce((sum, input) => sum + (Number(input.value) || 0), 0);
  const credit = [...document.querySelectorAll("[data-credit]")].reduce((sum, input) => sum + (Number(input.value) || 0), 0);
  byId("journal-debit-total").textContent = money(debit);
  byId("journal-credit-total").textContent = money(credit);
}

// Tambahkan satu baris rincian invoice: jenis JASA/TALANGAN dan jumlah rupiahnya.
function addInvoiceLine(type = "JASA", amount = "") {
  const row = document.createElement("div");
  row.className = "dynamic-row";
  row.innerHTML = `
    <label>Jenis baris
      <select data-line-type><option value="JASA"${type === "JASA" ? " selected" : ""}>JASA</option><option value="TALANGAN"${type === "TALANGAN" ? " selected" : ""}>TALANGAN</option></select>
    </label>
    <label>Jumlah (Rp)<input data-line-amount type="number" min="1" step="1" required value="${escapeHtml(amount)}" placeholder="0"></label>
    <button class="icon-button" type="button" aria-label="Hapus baris">×</button>
  `;
  row.querySelector(".icon-button").addEventListener("click", () => {
    // Invoice perlu minimal satu rincian.
    if (byId("invoice-lines").children.length <= 1) {
      showMessage("Invoice harus memiliki minimal satu baris.", true);
      return;
    }
    row.remove();
  });
  byId("invoice-lines").append(row);
}

// Tambahkan satu baris untuk nomor DO dan angka pembagi biaya vendor.
function addVendorLine(doId = "", weight = "1") {
  const row = document.createElement("div");
  row.className = "dynamic-row vendor-row";
  row.innerHTML = `
    <label>Nomor DO<input data-do-id required value="${escapeHtml(doId)}" placeholder="DO-001"></label>
    <label>Bobot<input data-do-weight type="number" min="1" step="1" required value="${escapeHtml(weight)}"></label>
    <button class="icon-button" type="button" aria-label="Hapus DO">×</button>
  `;
  row.querySelector(".icon-button").addEventListener("click", () => {
    // Tagihan vendor harus dialokasikan ke setidaknya satu DO.
    if (byId("vendor-lines").children.length <= 1) {
      showMessage("Tagihan harus dialokasikan minimal ke satu DO.", true);
      return;
    }
    row.remove();
  });
  byId("vendor-lines").append(row);
}

// Cegah submit ganda dan ubah tulisan tombol saat formulir sedang diproses.
function setBusy(form, busy, label) {
  const button = form.querySelector('button[type="submit"]');
  if (!button) return;
  if (busy) {
    button.dataset.originalLabel = button.textContent;
    button.disabled = true;
    button.textContent = label;
  } else {
    button.disabled = false;
    button.textContent = button.dataset.originalLabel || label;
  }
}

// Atur apa yang terjadi saat formulir dikirim: kirim data, tampilkan hasil, lalu aktifkan tombol lagi.
function handleForm(form, submit, busyLabel = "Memproses...") {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    setBusy(form, true, busyLabel);
    try {
      const message = await submit(form);
      showMessage(message);
      await refreshDashboard();
    } catch (error) {
      showMessage(error.message, true);
    } finally {
      setBusy(form, false, busyLabel);
    }
  });
}

// Saat menu diklik, tampilkan halaman yang dipilih dan muat data terbaru.
function configureNavigation() {
  document.querySelectorAll(".nav-item").forEach((button) => {
    button.addEventListener("click", () => {
      const view = button.dataset.view;
      document.querySelectorAll(".nav-item").forEach((item) => item.classList.toggle("active", item === button));
      document.querySelectorAll(".screen").forEach((section) => section.classList.toggle("active", section.id === `view-${view}`));
      byId("page-title").textContent = pageDetails[view][0];
      byId("page-description").textContent = pageDetails[view][1];
      refreshDashboard().catch((error) => showMessage(error.message, true));
    });
  });
}

// Hubungkan setiap formulir dengan alamat server yang menangani datanya.
function configureForms() {
  byId("add-journal-line").addEventListener("click", addJournalLine);
  byId("add-invoice-line").addEventListener("click", () => addInvoiceLine());
  byId("add-do-line").addEventListener("click", () => addVendorLine());

  // Jurnal manual: kumpulkan tanggal, keterangan, akun, debit, dan kredit untuk dikirim.
  handleForm(byId("journal-form"), async (form) => {
    const baris = [...byId("journal-lines").children].map((row) => ({
      akun: row.querySelector("[data-account]").value,
      debit: Number(row.querySelector("[data-debit]").value) || 0,
      kredit: Number(row.querySelector("[data-credit]").value) || 0,
    }));
    const payload = { ...formDataObject(form), baris };
    const result = await request("/api/jurnal", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    form.reset();
    setDefaultDates();
    byId("journal-lines").replaceChildren();
    addJournalLine();
    addJournalLine();
    updateJournalTotals();
    return `Jurnal ${result.nomor} berhasil disimpan.`;
  }, "Menyimpan...");

  // Invoice: kirim nama customer, tanggal, dan rincian jasa atau talangan.
  handleForm(byId("invoice-form"), async (form) => {
    const baris = [...byId("invoice-lines").children].map((row) => ({
      tipe: row.querySelector("[data-line-type]").value,
      jumlah: Number(row.querySelector("[data-line-amount]").value),
    }));
    const result = await request("/api/invoice", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...formDataObject(form), baris }),
    });
    form.reset();
    setDefaultDates();
    byId("invoice-lines").replaceChildren();
    addInvoiceLine();
    return `Invoice ${result.nomor} berhasil dibuat (${money(result.total)}).`;
  }, "Membuat invoice...");

  // Penerimaan: kirim jumlah uang dan nama customer atau nomor tagihannya.
  handleForm(byId("receipt-form"), async (form) => {
    const values = formDataObject(form);
    const payload = {
      tanggal: values.tanggal,
      jumlah: Number(values.jumlah),
      nomor_invoice: values.nomor_invoice || undefined,
      customer: values.customer || undefined,
    };
    const result = await request("/api/penerimaan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    form.reset();
    setDefaultDates();
    return `Penerimaan ${result.nomor} dicatat. Dialokasikan ${money(result.dialokasikan)}; uang muka ${money(result.uang_muka)}.`;
  }, "Mencatat...");

  // Reklasifikasi: catat siapa pemilik uang yang sebelumnya belum diketahui.
  handleForm(byId("reclass-form"), async (form) => {
    const values = formDataObject(form);
    const payload = {
      nomor_penerimaan: values.nomor_penerimaan,
      tanggal: values.tanggal,
      customer: values.customer,
      nomor_invoice: values.nomor_invoice || undefined,
    };
    const result = await request("/api/penerimaan/reklasifikasi", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    form.reset();
    setDefaultDates();
    return `Uang berhasil direklasifikasi. Dialokasikan ${money(result.dialokasikan)}; uang muka ${money(result.uang_muka)}.`;
  }, "Memindahkan...");

  // Biaya vendor: kirim total tagihan dan DO yang akan berbagi biaya.
  handleForm(byId("vendor-form"), async (form) => {
    const values = formDataObject(form);
    const dos = [...byId("vendor-lines").children].map((row) => ({
      do_id: row.querySelector("[data-do-id]").value,
      bobot: Number(row.querySelector("[data-do-weight]").value),
    }));
    const result = await request("/api/biaya-vendor", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...values, jumlah: Number(values.jumlah), do: dos }),
    });
    form.reset();
    setDefaultDates();
    byId("vendor-lines").replaceChildren();
    addVendorLine();
    return `Tagihan ${result.nomor} berhasil dicatat dan dibagi ke ${result.alokasi.length} DO.`;
  }, "Mencatat biaya...");

  // Upload mutasi: kirim file CSV ke server.
  handleForm(byId("upload-form"), async (form) => {
    const result = await request("/api/mutasi/upload", {
      method: "POST",
      body: new FormData(form),
    });
    form.reset();
    byId("selected-file").textContent = "Belum ada file dipilih";
    return result.duplikat_file
      ? `File sudah pernah diimpor; ${result.dilewati} baris dilewati.`
      : `Upload selesai: ${result.diimpor} baris CR diimpor, ${result.dilewati} baris dilewati.`;
  }, "Mengunggah...");

  // Tutup buku: kirim bulan yang akan ditutup ke server.
  handleForm(byId("close-form"), async (form) => {
    const period = formDataObject(form).periode;
    const result = await request(`/api/periode/${encodeURIComponent(period)}/tutup`, { method: "POST" });
    return `Periode ${result.periode} berhasil ditutup.`;
  }, "Menutup...");

  // Pembatalan: minta server membuat catatan kebalikan dari dokumen.
  handleForm(byId("void-form"), async (form) => {
    const result = await request("/api/void", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(formDataObject(form)),
    });
    form.reset();
    setDefaultDates();
    return `Dokumen ${result.nomor_dokumen} dibatalkan dengan jurnal ${result.nomor_jurnal_pembalik}.`;
  }, "Membatalkan...");
}

// Isi tanggal dan periode default dengan tanggal lokal bila kolom masih kosong.
function setDefaultDates() {
  document.querySelectorAll('input[type="date"]').forEach((input) => {
    if (!input.value) input.value = today();
  });
  const period = today().slice(0, 7);
  if (!byId("period").value) byId("period").value = period;
  if (!document.querySelector('#close-form input[name="periode"]').value) {
    document.querySelector('#close-form input[name="periode"]').value = period;
  }
}

// Tampilkan nama file yang baru dipilih di formulir upload mutasi.
function configureUploadName() {
  document.querySelector('#upload-form input[type="file"]').addEventListener("change", (event) => {
    byId("selected-file").textContent = event.target.files[0]?.name || "Belum ada file dipilih";
  });
}

// Siapkan tombol dan formulir, lalu tampilkan data saat halaman dibuka.
function start() {
  configureNavigation();
  configureForms();
  configureUploadName();
  setDefaultDates();
  addJournalLine();
  addJournalLine();
  addInvoiceLine();
  addVendorLine();
  byId("refresh-button").addEventListener("click", () => {
    refreshDashboard().then(() => showMessage("Data berhasil diperbarui.")).catch((error) => showMessage(error.message, true));
  });
  byId("period").addEventListener("change", () => {
    const closePeriod = document.querySelector('#close-form input[name="periode"]');
    closePeriod.value = activePeriod();
    refreshDashboard().catch((error) => showMessage(error.message, true));
  });
  refreshDashboard().catch((error) => showMessage(error.message, true));
}

// Mulai menyiapkan aplikasi setelah isi halaman selesai dibaca browser.
document.addEventListener("DOMContentLoaded", start);
