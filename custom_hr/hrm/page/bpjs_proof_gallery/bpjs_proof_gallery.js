frappe.pages["bpjs-proof-gallery"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("BPJS Gallery"),
		single_column: true,
	});
	frappe.require("/assets/custom_hr/js/paging_area.js", () => {
		frappe.bpjs_proof_gallery = new BpjsProofGallery(page);
	});
};

const BPJS_STATUSES = ["Perlu Cek", "Disetujui", "Ditolak"];
const BPJS_PILLS = {
	"Perlu Cek": "amber",
	Disetujui: "green",
	Ditolak: "red",
};

function bpjsFormatRupiah(value) {
	const num = Number(value || 0);
	if (!num) return "-";
	return "Rp " + Math.round(num).toLocaleString("id-ID");
}

function bpjsStatusLabel(row) {
	if (row.review_status === "Disetujui" && row.auto_approved) {
		return __("Disetujui (Auto)");
	}
	if (row.ocr_status === "Menunggu" && row.review_status === "Perlu Cek") {
		return __("Memverifikasi OCR...");
	}
	return __(row.review_status || "Perlu Cek");
}

class BpjsProofGallery {
	constructor(page) {
		this.page = page;
		this.page.main.addClass("bg-page");
		this.rows = [];
		this.total = 0;
		this.request_id = 0;

		this.page.set_secondary_action(__("Refresh"), () => this.load(), "refresh");
		this.page.add_inner_button(__("Buka List"), () => frappe.set_route("List", "BPJS Payment Proof"));

		this.make_filters();
		this.$summary = $('<div class="bg-summary"></div>').appendTo(this.page.main);
		this.$grid = $('<div class="bg-grid"></div>').appendTo(this.page.main);
		this.paging = new custom_hr.PagingArea({ parent: this.page.main, on_change: () => this.load() });
		this.paging.$wrapper.addClass("bg-more");

		this.$grid.on("click", ".bg-card", (event) => {
			const row = this.rows.find((item) => item.name === event.currentTarget.dataset.name);
			this.open(row);
		});
		this.$grid.on("keydown", ".bg-card", (event) => {
			if (event.key === "Enter" || event.key === " ") {
				event.preventDefault();
				const row = this.rows.find((item) => item.name === event.currentTarget.dataset.name);
				this.open(row);
			}
		});

		this.refresh();
	}

	make_filters() {
		this.$filters = $('<div class="bg-filters"></div>').appendTo(this.page.main);
		this.controls = {};
		const doc = {};
		const add = (fieldname, df) => {
			const $wrapper = $(`<div class="bg-filter bg-f-${fieldname}"></div>`).appendTo(this.$filters);
			const control = frappe.ui.form.make_control({
				df: { fieldname, ...df },
				parent: $wrapper,
				doc,
				render_input: true,
			});
			control.refresh();
			this.controls[fieldname] = control;
		};

		const changed = () => this.refresh();
		const currentMonth = frappe.datetime.get_today().slice(0, 7);

		add("period_month", {
			label: __("Periode"),
			fieldtype: "Data",
			default: currentMonth,
			placeholder: "YYYY-MM",
		});
		this.controls.period_month.set_value(currentMonth);
		this.controls.period_month.$input.on("change", changed);

		add("company", {
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			placeholder: __("Semua Company"),
			change: changed,
		});
		add("outlet", {
			label: __("Outlet"),
			fieldtype: "Link",
			options: "Outlet",
			placeholder: __("Semua Outlet"),
			change: changed,
		});
		add("review_status", {
			label: __("Status Review"),
			fieldtype: "Select",
			options: ["", ...BPJS_STATUSES],
			change: changed,
		});
		add("search", {
			label: __("Cari"),
			fieldtype: "Data",
			placeholder: __("Nama karyawan / outlet"),
		});
		this.controls.search.$input.on(
			"input",
			frappe.utils.debounce(() => this.refresh(), 400),
		);
	}

	args() {
		const value = (name) => (this.controls[name]?.get_value() || "").trim() || null;
		return {
			period_month: value("period_month"),
			company: value("company"),
			outlet: value("outlet"),
			review_status: value("review_status"),
			search: value("search"),
		};
	}

	async refresh() {
		if (!this.paging) return;
		this.paging.page_index = 0;
		await this.load();
	}

	async load() {
		const request_id = ++this.request_id;
		this.$grid.html(`<div class="bg-empty">${__("Memuat galeri bukti BPJS...")}</div>`);
		this.paging.hide();
		try {
			const { message } = await frappe.call({
				method: "custom_hr.api.bpjs_proof.get_bpjs_proof_gallery",
				type: "GET",
				args: { ...this.args(), start: this.paging.start, page_length: this.paging.page_length },
			});
			if (request_id !== this.request_id) return;
			this.rows = message.rows || [];
			this.total = message.total || 0;
			this.render();
		} catch (err) {
			if (request_id === this.request_id) {
				const msg = err?.message || __("Gagal memuat BPJS Gallery.");
				this.$grid.html(`<div class="bg-empty">${frappe.utils.escape_html(msg)}</div>`);
			}
		}
	}

	render() {
		const esc = frappe.utils.escape_html;
		this.$summary.text(this.total ? __("{0} bukti bayar BPJS", [this.total]) : "");
		this.paging.render(this.total, this.rows.length > 0);
		if (!this.rows.length) {
			this.$grid.html(`<div class="bg-empty">${__("Belum ada bukti bayar BPJS untuk filter ini.")}</div>`);
			return;
		}

		const thumb = (url, shortLabel, matched) => {
			const markClass = matched ? "bg-tag-ok" : "bg-tag-warn";
			const markText = matched ? `${shortLabel}: OK` : `${shortLabel}: Cek`;
			const imgHtml =
				url && url !== "pending"
					? `<img loading="lazy" src="${esc(url)}" alt="${esc(shortLabel)}">`
					: `<span class="bg-no-img">-</span>`;
			return `<div class="bg-thumb">${imgHtml}<span class="bg-thumb-tag ${markClass}">${esc(markText)}</span></div>`;
		};

		this.$grid.html(
			this.rows
				.map((row) => {
					const pillTone = BPJS_PILLS[row.review_status] || "amber";
					const subLine = [...new Set([row.outlet, row.company].filter(Boolean))].join(" · ");
					const nominalLine = `Kes ${bpjsFormatRupiah(row.kesehatan_detected_amount)} · KT ${bpjsFormatRupiah(row.kt_detected_amount)}`;
					return `
					<div class="bg-card" role="button" tabindex="0" data-name="${esc(row.name)}">
						<div class="bg-pair">
							${thumb(row.kesehatan_image, "Kes", row.kesehatan_matched)}
							${thumb(row.kt_image, "KT", row.kt_matched)}
							<span class="bg-pill bg-pill-${pillTone}">${esc(bpjsStatusLabel(row))}</span>
						</div>
						<div class="bg-card-body">
							<div class="bg-name">${esc(row.employee_name || row.employee)}</div>
							<div class="bg-line bg-muted">${esc(subLine || row.employee)}</div>
							<div class="bg-line">${esc(row.period_month)} · ${esc(nominalLine)}</div>
							<div class="bg-line bg-muted">${esc(row.submitted_at ? frappe.datetime.str_to_user(row.submitted_at) : "-")}</div>
						</div>
					</div>`;
				})
				.join(""),
		);
	}

	open(row) {
		if (!row) return;
		const esc = frappe.utils.escape_html;
		const dialog = new frappe.ui.Dialog({
			title: `${row.employee_name || row.employee} · ${row.period_month}${row.outlet ? " · " + row.outlet : ""}`,
			size: "extra-large",
			fields: [
				{ fieldname: "receipts", fieldtype: "HTML" },
				{
					fieldname: "review_status",
					fieldtype: "Select",
					label: __("Status Review"),
					options: BPJS_STATUSES.join("\n"),
					default: row.review_status,
				},
				{
					fieldname: "review_note",
					fieldtype: "Small Text",
					label: __("Catatan HRD"),
					default: row.review_note || "",
				},
			],
			primary_action_label: __("Simpan Review"),
			primary_action: async (values) => {
				const { message } = await frappe.call({
					method: "custom_hr.api.bpjs_proof.review_bpjs_proof",
					type: "POST",
					args: { name: row.name, status: values.review_status, note: values.review_note || "" },
					freeze: true,
				});
				Object.assign(row, message);
				dialog.hide();
				frappe.show_alert({ message: __("Review tersimpan."), indicator: "green" });
				this.render();
			},
			secondary_action_label: __("Buka Dokumen"),
			secondary_action: () => frappe.set_route("Form", "BPJS Payment Proof", row.name),
		});

		const render_receipts = () => {
			const card = (title, url, matched, expected, detected, nameLine, score, summary) => {
				const badgeTone = matched ? "green" : "amber";
				const badgeLabel = matched ? __("Cocok") : __("Perlu Cek");
				const media =
					url && url !== "pending"
						? `<a href="${esc(url)}" target="_blank" rel="noopener"><img src="${esc(url)}" alt="${esc(title)}"></a>`
						: `<div class="bg-empty-img">${__("Belum ada gambar")}</div>`;
				return `
				<div class="bg-detail-card">
					<div class="bg-detail-head">
						<strong>${esc(title)}</strong>
						<span class="bg-pill-inline bg-pill-${badgeTone}">${esc(badgeLabel)}</span>
					</div>
					<div class="bg-detail-img">${media}</div>
					<div class="bg-detail-meta">
						<div><span>${__("Acuan")}:</span> <strong>${esc(bpjsFormatRupiah(expected))}</strong></div>
						<div><span>${__("Terbaca")}:</span> <strong>${esc(bpjsFormatRupiah(detected))}</strong></div>
						<div><span>${__("Nama")}:</span> ${esc(nameLine || "-")} (${Number(score || 0).toFixed(0)}%)</div>
						<div class="bg-muted">${esc(summary || "-")}</div>
					</div>
				</div>`;
			};

			const dupHtml = row.duplicate_warning
				? `<div class="alert alert-danger" style="margin-bottom:10px"><strong>${__("Peringatan Duplikat")}:</strong> ${esc(row.duplicate_warning)}</div>`
				: "";
			const reviewerHtml = row.reviewed_by
				? `<div class="bg-reviewed">${esc(__("Direview oleh {0}", [row.reviewed_by]))}</div>`
				: row.auto_approved
					? `<div class="bg-reviewed">${esc(__("Disetujui otomatis oleh OCR"))}</div>`
					: "";

			dialog.fields_dict.receipts.$wrapper.html(`
				${dupHtml}
				<div class="bg-detail-grid">
					${card(
						__("BPJS Kesehatan"),
						row.kesehatan_image,
						row.kesehatan_matched,
						row.kesehatan_expected_amount,
						row.kesehatan_detected_amount,
						row.kesehatan_detected_name,
						row.kesehatan_name_score,
						row.kesehatan_summary,
					)}
					${card(
						__("BPJS Ketenagakerjaan"),
						row.kt_image,
						row.kt_matched,
						row.kt_expected_amount,
						row.kt_detected_amount,
						row.kt_detected_name,
						row.kt_name_score,
						row.kt_summary,
					)}
				</div>
				${reviewerHtml}
			`);
		};

		dialog.add_custom_action(
			__("Baca Ulang OCR"),
			async () => {
				const { message } = await frappe.call({
					method: "custom_hr.api.bpjs_proof.recheck_bpjs_proof",
					type: "POST",
					args: { name: row.name },
					freeze: true,
					freeze_message: __("Membaca ulang bukti dengan OCR..."),
				});
				Object.assign(row, message);
				dialog.set_value("review_status", row.review_status);
				dialog.set_value("review_note", row.review_note || "");
				render_receipts();
				this.render();
				frappe.show_alert({
					message: `${__("Hasil OCR")}: ${__(message.ocr_status)} (${__(message.review_status)})`,
					indicator: message.review_status === "Disetujui" ? "green" : "orange",
				});
			},
			"btn-default",
		);

		render_receipts();
		dialog.show();
	}
}
