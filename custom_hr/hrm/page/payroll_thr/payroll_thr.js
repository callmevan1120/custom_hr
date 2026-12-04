frappe.pages["payroll-thr"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Hitung & Generate THR"), single_column: true });
	frappe.payroll_thr = new PayrollThrPage(page);
};

const THR_MONTHS = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"];

class PayrollThrPage {
	constructor(page) {
		this.page = page;
		this.page.main.addClass("thr-page");
		this.data = null;
		this.request_id = 0;

		this.page.set_primary_action(__("Generate Additional Salary"), () => this.generate(), "check");
		this.page.set_secondary_action(__("Export Excel"), () => this.export_excel(), "download");
		this.page.add_inner_button(__("Reset ke Hitungan Sistem"), () => this.apply_suggested());
		this.page.add_inner_button(__("Refresh"), () => this.refresh());

		this.make_filters();
		this.$banner = $('<div></div>').appendTo(this.page.main);
		this.$summary = $('<div class="thr-summary"></div>').appendTo(this.page.main);
		this.$table = $('<div class="thr-table-wrap"></div>').appendTo(this.page.main);

		this.$table.on("input", "input.thr-cell", (event) => this.edited(event.currentTarget));
		this.refresh();
	}

	periods() {
		const today = frappe.datetime.str_to_obj(frappe.datetime.get_today());
		const current = new Date(today.getFullYear(), today.getMonth() + (today.getDate() > 25 ? 1 : 0), 1);
		return Array.from({ length: 13 }, (_, i) => {
			const d = new Date(current.getFullYear(), current.getMonth() - i + 1, 1);
			const value = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
			return { value, label: `${THR_MONTHS[d.getMonth()]} ${d.getFullYear()}` };
		});
	}

	make_filters() {
		const $filters = $('<div class="thr-filters"></div>').appendTo(this.page.main);
		this.controls = {};
		const doc = {};
		const add = (fieldname, df) => {
			const $wrapper = $(`<div class="thr-filter"></div>`).appendTo($filters);
			const control = frappe.ui.form.make_control({ df: { fieldname, ...df }, parent: $wrapper, doc, render_input: true });
			control.refresh();
			this.controls[fieldname] = control;
		};
		const periods = this.periods();
		this.default_month = periods[1].value;
		add("month", { label: __("Periode Pembayaran"), fieldtype: "Select", options: periods, default: periods[1].value, change: () => this.refresh() });
		this.controls.month.set_value(periods[1].value);
		add("cutoff_date", { label: __("Patokan Hari Raya"), fieldtype: "Date", default: frappe.datetime.get_today(), change: () => this.refresh() });
		this.controls.cutoff_date.set_value(frappe.datetime.get_today());
		add("company", {
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			placeholder: __("Semua Company"),
			get_query: () => ({ query: "custom_hr.services.payroll_access.payroll_company_query" }),
			change: () => this.refresh(),
		});
		add("rounding_mode", {
			label: __("Pembulatan Masa Kerja"),
			fieldtype: "Select",
			options: [
				{ value: "auto", label: __("Otomatis (Outlet bulat ke atas, PH desimal)") },
				{ value: "ceiling", label: __("Bulatkan ke atas semua") },
				{ value: "exact", label: __("Desimal semua (hari / 30)") },
			],
			default: "auto",
			change: () => this.refresh(),
		});
		this.controls.rounding_mode.set_value("auto");
		add("min_months", { label: __("Min. Masa Kerja (Bln)"), fieldtype: "Float", default: 1, change: () => this.refresh() });
		this.controls.min_months.set_value(1);
		add("search", { label: __("Cari"), fieldtype: "Data", placeholder: __("Nama, ID, atau NIP") });
		this.controls.search.$input.on("input", frappe.utils.debounce(() => this.refresh(), 450));
	}

	args() {
		const value = (name) => this.controls[name].get_value();
		return {
			month: value("month") || this.default_month,
			cutoff_date: value("cutoff_date") || frappe.datetime.get_today(),
			company: value("company") || null,
			rounding_mode: value("rounding_mode") || "auto",
			min_months: value("min_months") ?? 1,
			search: value("search") || null,
		};
	}

	async refresh() {
		const request_id = ++this.request_id;
		this.$table.html(`<div class="thr-empty">${__("Menghitung THR...")}</div>`);
		try {
			const { message } = await frappe.call({ method: "custom_hr.api.payroll_thr.get_thr_preview", type: "GET", args: this.args() });
			if (request_id !== this.request_id) return;
			this.data = message;
			this.render();
		} catch {
			if (request_id === this.request_id) this.$table.html(`<div class="thr-empty">${__("Gagal memuat data THR.")}</div>`);
		}
	}

	render() {
		const esc = frappe.utils.escape_html;
		const rows = this.data?.rows || [];
		this.$banner.empty();
		this.$summary.empty();

		const warnings = [];
		if (!this.data.component_exists) {
			warnings.push(__("Salary Component THR belum ada. Jalankan bench migrate terlebih dahulu."));
		}
		if (this.data.missing_doj) {
			warnings.push(__("{0} karyawan belum memiliki Tanggal Masuk (date_of_joining), sehingga THR-nya 0.", [this.data.missing_doj]));
		}
		if (warnings.length) {
			this.$banner.html(`<div class="thr-banner">${warnings.map((w) => `<div>${esc(w)}</div>`).join("")}</div>`);
		}

		if (!rows.length) {
			this.$table.html(`<div class="thr-empty">${__("Tidak ada karyawan dengan Salary Structure Assignment pada periode ini.")}</div>`);
			this.update_summary();
			return;
		}

		let company = null;
		const body = rows.map((row) => {
			const group = row.company !== company
				? `<tr class="thr-group"><td colspan="14"><span>${esc(row.company)}</span><span class="thr-group-count">${__("{0} karyawan", [rows.filter((r) => r.company === row.company).length])}</span></td></tr>`
				: "";
			company = row.company;
			const locked = row.locked || row.multiple;
			const title = row.locked ? __("Slip gaji periode ini sudah disubmit") : row.multiple ? __("Ada lebih dari satu Additional Salary THR") : "";
			const changed = !locked && this.parse(row.amount) !== this.parse(row.saved_thr);
			const place = row.outlet || row.department || "-";
			return `${group}<tr class="${row.locked ? "thr-locked" : ""}">
				<td class="thr-name">
					<div class="thr-emp">${esc(row.employee_name || row.employee)}${row.locked ? ` <span title="${esc(title)}">${frappe.utils.icon("lock", "xs")}</span>` : ""}</div>
					<div class="thr-sub">${esc(row.nip || row.employee)} · ${esc(row.category)}</div>
				</td>
				<td>${esc(place)}</td>
				<td>${esc(row.designation || "-")}</td>
				<td class="thr-center ${row.missing_doj ? "thr-warn" : ""}">${esc(row.date_of_joining || __("Kosong"))}</td>
				<td class="thr-num">${row.tenure_months ?? 0}</td>
				<td class="thr-num">${this.money(row.gaji_pokok)}</td>
				<td class="thr-num">${this.money(row.uang_makan)}</td>
				<td class="thr-num">${this.money(row.transport)}</td>
				<td class="thr-num">${this.money(row.tunjangan_jabatan + row.tunjangan_resiko)}</td>
				<td class="thr-num"><b>${this.money(row.base_thp)}</b></td>
				<td class="thr-num">${this.money(row.suggested_thr)}</td>
				<td class="thr-num">${this.money(row.saved_thr)}</td>
				<td class="thr-num">
					<input class="thr-cell${changed ? " thr-pending" : ""}" type="text" inputmode="numeric"
						data-employee="${esc(row.employee)}"
						data-saved="${row.saved_thr || 0}"
						data-suggested="${row.suggested_thr || 0}"
						value="${this.fmt(row.amount)}" placeholder="0" ${locked ? "disabled" : ""} title="${esc(title)}">
				</td>
				<td class="${row.missing_doj || !row.eligible ? "thr-warn" : ""}">${esc(row.status_note || "")}</td>
			</tr>`;
		}).join("");

		this.$table.html(`<table class="thr-table">
			<thead>
				<tr>
					<th class="thr-name">${__("Karyawan")}</th>
					<th>${__("Outlet / Dept")}</th>
					<th>${__("Jabatan")}</th>
					<th class="thr-center">${__("Tgl Masuk")}</th>
					<th class="thr-num">${__("Masa Kerja (Bln)")}</th>
					<th class="thr-num">${__("Gaji Pokok")}</th>
					<th class="thr-num">${__("Uang Makan")}</th>
					<th class="thr-num">${__("Transport")}</th>
					<th class="thr-num">${__("Tunj. Jabatan/Resiko")}</th>
					<th class="thr-num">${__("Dasar THP")}</th>
					<th class="thr-num">${__("Saran THR")}</th>
					<th class="thr-num">${__("Tersimpan")}</th>
					<th class="thr-num">${__("THR Dibayarkan")}</th>
					<th>${__("Keterangan")}</th>
				</tr>
			</thead>
			<tbody>${body}</tbody>
			<tfoot>
				<tr>
					<td class="thr-name">${__("Total")}</td>
					<td colspan="8"></td>
					<td class="thr-num" data-foot="base_thp"></td>
					<td class="thr-num" data-foot="suggested"></td>
					<td class="thr-num" data-foot="saved"></td>
					<td class="thr-num" data-foot="input"></td>
					<td></td>
				</tr>
			</tfoot>
		</table>`);
		this.update_summary();
	}

	edited(input) {
		const raw = String(input.value || "").replace(/\D/g, "");
		input.value = raw ? format_number(Number(raw), null, 0) : "";
		$(input).toggleClass("thr-pending", this.parse(input.value) !== this.parse(input.dataset.saved));
		this.update_summary();
	}

	apply_suggested() {
		this.$table.find("input.thr-cell:not(:disabled)").each((_, el) => {
			const suggested = this.parse(el.dataset.suggested);
			el.value = this.fmt(suggested);
			$(el).toggleClass("thr-pending", suggested !== this.parse(el.dataset.saved));
		});
		this.update_summary();
	}

	pending_changes() {
		return this.$table.find("input.thr-cell:not(:disabled)").get()
			.map((el) => ({ employee: el.dataset.employee, amount: this.parse(el.value), saved: this.parse(el.dataset.saved) }))
			.filter((row) => row.amount !== row.saved);
	}

	update_summary() {
		if (!this.data) return;
		const rows = this.data.rows || [];
		const sum = (fn) => rows.reduce((acc, r) => acc + (Number(fn(r)) || 0), 0);
		const input_total = this.$table.find("input.thr-cell").get().reduce((acc, el) => acc + this.parse(el.value), 0);
		const pending = this.pending_changes().length;

		this.$table.find('[data-foot="base_thp"]').text(this.money(sum((r) => r.base_thp)));
		this.$table.find('[data-foot="suggested"]').text(this.money(sum((r) => r.suggested_thr)));
		this.$table.find('[data-foot="saved"]').text(this.money(sum((r) => r.saved_thr)));
		this.$table.find('[data-foot="input"]').text(this.money(input_total));

		const cards = [
			{ label: __("Karyawan"), value: `${rows.length} (${this.data.eligible} ${__("berhak")})` },
			{ label: __("Total Saran Sistem"), value: this.money(sum((r) => r.suggested_thr)) },
			{ label: __("Total Tersimpan"), value: this.money(sum((r) => r.saved_thr)) },
			{ label: __("Akan Disimpan"), value: this.money(input_total), sub: __("{0} perubahan belum disimpan", [pending]) },
		];
		this.$summary.html(cards.map((c) => `
			<div class="thr-card">
				<div class="thr-card-label">${esc_html(c.label)}</div>
				<div class="thr-card-value">${esc_html(c.value)}</div>
				${c.sub ? `<div class="thr-card-sub">${esc_html(c.sub)}</div>` : ""}
			</div>
		`).join(""));

		function esc_html(v) { return frappe.utils.escape_html(v); }
	}

	generate() {
		const changes = this.pending_changes();
		if (!changes.length) {
			frappe.msgprint(__("Tidak ada perubahan THR yang perlu disimpan."));
			return;
		}
		const { month } = this.args();
		frappe.confirm(
			__("Generate / perbarui Additional Salary THR untuk {0} karyawan pada periode {1}?", [changes.length, month]),
			() => {
				frappe.call({
					method: "custom_hr.api.payroll_thr.save_thr",
					args: { month, changes: changes.map(({ employee, amount }) => ({ employee, amount })) },
					freeze: true,
					freeze_message: __("Menyimpan Additional Salary THR..."),
					callback: (r) => {
						const msg = r.message || {};
						frappe.show_alert({
							message: __("THR disimpan: {0} dibuat, {1} diperbarui, {2} dibatalkan.", [msg.create || 0, msg.replace || 0, msg.cancel || 0]),
							indicator: "green",
						});
						this.refresh();
					},
				});
			}
		);
	}

	export_excel() {
		const params = new URLSearchParams();
		Object.entries(this.args()).forEach(([k, v]) => {
			if (v !== null && v !== undefined && v !== "") params.set(k, v);
		});
		window.open(`/api/method/custom_hr.api.payroll_thr.export_thr_excel?${params.toString()}`, "_blank");
	}

	parse(text) {
		return Number(String(text || "").replace(/\D/g, "")) || 0;
	}

	fmt(value) {
		const n = Number(value) || 0;
		return n ? format_number(n, null, 0) : "";
	}

	money(value) {
		return format_currency(Number(value) || 0, frappe.boot.sysdefaults.currency, 0);
	}
}
