// Native 1:1 Inter Company Journal Entry generator for Payroll Entry (List + Form).

const IC_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

function ic_payroll_periods() {
	const today = frappe.datetime.str_to_obj(frappe.datetime.get_today());
	const current = new Date(today.getFullYear(), today.getMonth() + (today.getDate() > 25 ? 1 : 0), 1);
	return Array.from({ length: 13 }, (_, i) => {
		const d = new Date(current.getFullYear(), current.getMonth() - i + 1, 1);
		return { value: `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`, label: `${IC_MONTHS[d.getMonth()]} ${d.getFullYear()}` };
	});
}

frappe.ui.form.on("Payroll Entry", {
	refresh(frm) {
		if (frm.doc.docstatus === 1 && frm.doc.company && frm.doc.company !== "PT. JUARA ROTI INDONESIA" && frappe.model.can_create("Journal Entry")) {
			frm.add_custom_button(__("Buat Jurnal Intercompany"), () => open_payroll_intercompany(frm));
		}
	},
});

function ic_inject_style() {
	if (document.getElementById("ic-payroll-style")) return;
	const style = document.createElement("style");
	style.id = "ic-payroll-style";
	style.textContent = `
		.ic-table { border: 1px solid var(--border-color); border-radius: 6px; overflow: hidden; margin-top: 6px; }
		.ic-list { max-height: 330px; overflow-y: auto; }
		.ic-row, .ic-head { display: grid; grid-template-columns: 26px 1.6fr 1.3fr 60px 135px 1.2fr; gap: 10px; align-items: center; padding: 8px 12px; margin: 0; font-size: 12.5px; }
		.ic-head { background: var(--subtle-fg); border-bottom: 1px solid var(--border-color); font-weight: 600; font-size: 12px; color: var(--text-muted); }
		.ic-row { border-bottom: 1px solid var(--border-color); font-weight: normal; }
		.ic-row:last-child { border-bottom: 0; }
		.ic-num { text-align: right; font-variant-numeric: tabular-nums; }
		.ic-sub { font-size: 11px; color: var(--text-muted); margin-top: 2px; }
		.ic-acc-pick { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
		.ic-acc-btn { font-size: 11px; padding: 1px 6px; }
		.ic-summary { padding-top: 8px; font-size: 12px; color: var(--text-muted); }
		.ic-empty { padding: 24px; text-align: center; color: var(--text-muted); border: 1px dashed var(--border-color); border-radius: 6px; }
	`;
	document.head.appendChild(style);
}

function open_payroll_intercompany(frm = null, list_view = null) {
	ic_inject_style();
	const esc = frappe.utils.escape_html;
	const single_entry = Boolean(frm?.doc?.name);
	const periods = ic_payroll_periods();
	const default_period = periods[1].value;
	const money = (v, cur) => format_currency(v || 0, cur || frappe.boot.sysdefaults.currency, 0);

	let rows = [];
	let selected = new Set();
	const account_overrides = {};
	let initializing = true;

	const fields = [
		...(single_entry
			? []
			: [
				{
					fieldname: "month",
					fieldtype: "Select",
					label: __("Periode"),
					options: periods,
					default: default_period,
					change: () => {
						if (!initializing) {
							dialog.set_value("batch_ref", `IC-PAY-${month()}`);
							load();
						}
					},
				},
			]),
		{
			fieldname: "posting_date",
			fieldtype: "Date",
			label: __("Posting Date"),
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
		{
			fieldname: "batch_ref",
			fieldtype: "Data",
			label: __("No. Referensi Batch"),
			default: single_entry ? frm.doc.name : `IC-PAY-${default_period}`,
		},
		{ fieldname: "col1", fieldtype: "Column Break" },
		{
			fieldname: "payer_company",
			fieldtype: "Link",
			label: __("Company Pembayar"),
			options: "Company",
			default: "PT. JUARA ROTI INDONESIA",
			reqd: 1,
			change: () => {
				if (!initializing) {
					dialog.set_value("payer_bank_account", "");
					dialog.set_value("payer_receivable_account", "");
					load();
				}
			},
		},
		{
			fieldname: "payer_bank_account",
			fieldtype: "Link",
			label: __("Akun Bank Pembayar (JURI)"),
			options: "Account",
			reqd: 1,
			get_query: () => ({
				filters: {
					company: dialog.get_value("payer_company") || "PT. JUARA ROTI INDONESIA",
					account_type: ["in", ["Bank", "Cash"]],
					is_group: 0,
					disabled: 0,
				},
			}),
		},
		{
			fieldname: "payer_receivable_account",
			fieldtype: "Link",
			label: __("Akun Piutang Internal (JURI)"),
			options: "Account",
			reqd: 1,
			get_query: () => ({
				filters: {
					company: dialog.get_value("payer_company") || "PT. JUARA ROTI INDONESIA",
					is_group: 0,
					disabled: 0,
				},
			}),
		},
		{ fieldname: "sec_opts", fieldtype: "Section Break", hide_border: 1 },
		{
			fieldname: "outlet_fallback_number",
			fieldtype: "Data",
			label: __("No. Akun Kredit Outlet Fallback (Opsional)"),
			description: __("Diisi hanya jika akun di Payroll Settings belum ada di CoA Outlet dan ingin memakai nomor akun yang sudah ada."),
			change: () => { if (!initializing) load(); },
		},
		{ fieldname: "col2", fieldtype: "Column Break" },
		{
			fieldname: "search",
			fieldtype: "Data",
			label: __("Filter Outlet"),
			placeholder: __("Nama company / Payroll Entry..."),
		},
		{
			fieldname: "submit_je",
			fieldtype: "Check",
			label: __("Langsung Submit Jurnal (jika tidak dicentang, dibuat Draft dulu)"),
			default: 0,
		},
		{ fieldname: "sec_tbl", fieldtype: "Section Break", hide_border: 1 },
		{ fieldname: "targets", fieldtype: "HTML" },
	];

	const dialog = new frappe.ui.Dialog({
		title: single_entry ? __("Buat Jurnal Intercompany ({0})", [frm.doc.name]) : __("Buat Jurnal Intercompany Payroll"),
		size: "extra-large",
		fields,
		primary_action_label: __("Buat Jurnal Intercompany"),
		primary_action: run,
	});

	const $box = dialog.fields_dict.targets.$wrapper;
	const month = () => (single_entry ? "" : dialog.get_value("month") || default_period);
	dialog.fields_dict.search.$input.on("input", () => filter_rows());

	function effective_credit_account(row) {
		return account_overrides[row.payroll_entry] || row.outlet_credit_account || "";
	}

	function row_is_ready(row) {
		return !row.existing_je && row.slips > 0 && row.amount > 0 && row.payroll_payable_account && Boolean(effective_credit_account(row));
	}

	function filter_rows() {
		const q = (dialog.get_value("search") || "").trim().toLowerCase();
		$box.find(".ic-row").each((_, el) => $(el).toggle(!q || (el.dataset.search || "").includes(q)));
		sync_all();
	}

	function sync_all() {
		const all = $box.find(".ic-all").get(0);
		if (!all) return;
		const inputs = $box.find(".ic-ready-list .ic-row:visible input[type='checkbox']").get();
		const checked = inputs.filter((el) => el.checked).length;
		all.checked = inputs.length > 0 && checked === inputs.length;
		all.indeterminate = checked > 0 && checked < inputs.length;
	}

	function summarize() {
		const picked = rows.filter((r) => selected.has(r.payroll_entry));
		const total = picked.reduce((acc, r) => acc + (r.amount || 0), 0);
		$box.find(".ic-summary").text(
			picked.length
				? __("Dipilih: {0} Outlet · Total Transfer: {1}", [picked.length, money(total)])
				: __("Belum ada outlet dipilih.")
		);
		dialog.set_primary_action(
			picked.length ? __("Buat Jurnal Intercompany ({0})", [picked.length]) : __("Buat Jurnal Intercompany"),
			run
		);
		dialog.get_primary_btn().prop("disabled", !picked.length);
		sync_all();
	}

	function pick_outlet_account(row) {
		const picker = new frappe.ui.Dialog({
			title: __("Pilih Akun Kredit untuk {0}", [row.company]),
			fields: [
				{
					fieldname: "account",
					fieldtype: "Link",
					label: __("Akun Lawan ({0})", [row.company]),
					options: "Account",
					reqd: 1,
					default: effective_credit_account(row),
					get_query: () => ({
						filters: { company: row.company, is_group: 0, disabled: 0 },
					}),
				},
			],
			primary_action_label: __("Pakai Akun"),
			primary_action: (vals) => {
				account_overrides[row.payroll_entry] = vals.account;
				picker.hide();
				render();
			},
		});
		picker.show();
	}

	function status_html(row) {
		if (row.existing_je) {
			const st = row.existing_docstatus === 1 ? __("Submitted") : __("Draft");
			const pair = row.paired_je
				? `<div class="ic-sub">↔ <a href="/app/journal-entry/${encodeURIComponent(row.paired_je)}" target="_blank">${esc(row.paired_je)}</a></div>`
				: "";
			return `<a href="/app/journal-entry/${encodeURIComponent(row.existing_je)}" target="_blank">${esc(row.existing_je)}</a> (${esc(st)})${pair}`;
		}
		return `<span class="text-danger">${esc(row.reason || __("Belum siap"))}</span>`;
	}

	function render() {
		if (!rows.length) {
			$box.html(`<div class="ic-empty">${__("Tidak ada Payroll Entry Outlet yang sudah disubmit pada pilihan ini.")}</div>`);
			return summarize();
		}

		const ready = rows.filter(row_is_ready);
		const blocked = rows.filter((r) => !row_is_ready(r));
		selected = new Set([...selected].filter((pe) => ready.some((r) => r.payroll_entry === pe)));
		if (single_entry && ready.length === 1 && !selected.size) {
			selected.add(ready[0].payroll_entry);
		}

		const make_row = (r, can_pick) => {
			const acc = effective_credit_account(r);
			const search_key = `${r.company} ${r.payroll_entry}`.toLowerCase();
			const check = can_pick
				? `<input type="checkbox" data-pe="${esc(r.payroll_entry)}"${selected.has(r.payroll_entry) ? " checked" : ""}>`
				: `<span></span>`;
			const acc_cell = r.existing_je
				? status_html(r)
				: `<div class="ic-acc-pick">
					<span>${acc ? esc(acc) : `<span class="text-danger">${esc(__("Akun belum ditemukan"))}</span>`}</span>
					<button type="button" class="btn btn-xs btn-default ic-acc-btn" data-pick-pe="${esc(r.payroll_entry)}">${__("Pilih")}</button>
				</div>
				${!can_pick && r.reason && acc ? `<div class="ic-sub text-danger">${esc(r.reason)}</div>` : ""}`;
			return `<div class="ic-row" data-search="${esc(search_key)}">
				${check}
				<div>
					<a href="/app/payroll-entry/${encodeURIComponent(r.payroll_entry)}" target="_blank"><b>${esc(r.company)}</b></a>
					<div class="ic-sub">${esc(r.payroll_entry)}</div>
				</div>
				<div>${acc_cell}</div>
				<div class="ic-num">${r.slips}</div>
				<div class="ic-num"><b>${money(r.amount, r.currency)}</b></div>
				<div class="ic-sub">${esc((r.payroll_payable_account || "-").replace(/ - [^-]+$/, ""))}</div>
			</div>`;
		};

		$box.html(`
			${ready.length
				? `<div class="ic-table">
					<label class="ic-head">
						<input type="checkbox" class="ic-all">
						<div>${__("Outlet / Payroll Entry ({0} siap)", [ready.length])}</div>
						<div>${__("Akun Kredit Outlet")}</div>
						<div class="ic-num">${__("Slip")}</div>
						<div class="ic-num">${__("Net Pay")}</div>
						<div>${__("Hutang Gaji Outlet")}</div>
					</label>
					<div class="ic-list ic-ready-list">${ready.map((r) => make_row(r, true)).join("")}</div>
				</div>`
				: `<div class="ic-empty">${__("Belum ada Outlet yang siap dibuatkan jurnal intercompany.")}</div>`}
			${blocked.length
				? `<details style="margin-top:10px;"${ready.length ? "" : " open"}>
					<summary style="cursor:pointer;font-size:12.5px;color:var(--text-muted);">${__("Sudah dibuat / perlu dilengkapi ({0})", [blocked.length])}</summary>
					<div class="ic-table"><div class="ic-list">${blocked.map((r) => make_row(r, false)).join("")}</div></div>
				</details>`
				: ""}
			<div class="ic-summary"></div>
		`);

		$box.find(".ic-all").on("change", (ev) => {
			$box.find(".ic-ready-list .ic-row:visible input[type='checkbox']").each((_, el) => {
				el.checked = ev.target.checked;
				selected[el.checked ? "add" : "delete"](el.dataset.pe);
			});
			summarize();
		});
		$box.find(".ic-ready-list").on("change", "input[type='checkbox']", (ev) => {
			selected[ev.target.checked ? "add" : "delete"](ev.target.dataset.pe);
			summarize();
		});
		$box.find("[data-pick-pe]").on("click", (ev) => {
			const pe_name = ev.currentTarget.dataset.pickPe;
			const target_row = rows.find((r) => r.payroll_entry === pe_name);
			if (target_row) pick_outlet_account(target_row);
		});
		filter_rows();
		summarize();
	}

	async function load() {
		$box.html(`<div class="ic-empty">${__("Memuat daftar Payroll Entry Outlet...")}</div>`);
		const { message: data } = await frappe.call({
			method: "custom_hr.api.payroll_intercompany.get_intercompany_targets",
			type: "GET",
			args: {
				month: single_entry ? null : month(),
				payroll_entry: single_entry ? frm.doc.name : null,
				payer_company: dialog.get_value("payer_company") || null,
				outlet_fallback_number: dialog.get_value("outlet_fallback_number") || null,
			},
		});
		if (!data) return;
		initializing = true;
		if (data.payer_company && !dialog.get_value("payer_company")) {
			dialog.set_value("payer_company", data.payer_company);
		}
		if (data.receivable_account && !dialog.get_value("payer_receivable_account")) {
			dialog.set_value("payer_receivable_account", data.receivable_account);
		}
		if (data.bank_accounts?.length && !dialog.get_value("payer_bank_account")) {
			const prefer = data.bank_accounts.find((a) => String(a.account_number || "").startsWith("1121.009")) || data.bank_accounts[0];
			dialog.set_value("payer_bank_account", prefer.name);
		}
		if (!single_entry && data.start_date && data.end_date) {
			dialog.set_df_property("month", "description", `${frappe.datetime.str_to_user(data.start_date)} – ${frappe.datetime.str_to_user(data.end_date)}`);
		}
		initializing = false;
		rows = data.rows || [];
		render();
	}

	async function run() {
		const values = dialog.get_values();
		if (!values) return;
		const targets = rows.filter((r) => selected.has(r.payroll_entry));
		if (!targets.length) return frappe.msgprint(__("Pilih minimal satu outlet."));
		const do_submit = Boolean(values.submit_je);
		const question = do_submit
			? __("Buat dan langsung SUBMIT {0} pasang Inter Company Journal Entry ({1} jurnal)?", [targets.length, targets.length * 2])
			: __("Buat {0} pasang Inter Company Journal Entry sebagai DRAFT?", [targets.length]);

		frappe.confirm(question, async () => {
			dialog.hide();
			const ok_list = [];
			const failed = [];
			for (const [idx, row] of targets.entries()) {
				frappe.show_progress(__("Membuat Jurnal Intercompany"), idx, targets.length, esc(row.company), true);
				try {
					const { message: res } = await frappe.call({
						method: "custom_hr.api.payroll_intercompany.create_intercompany_journal",
						args: {
							payroll_entry: row.payroll_entry,
							posting_date: values.posting_date,
							payer_company: values.payer_company,
							payer_bank_account: values.payer_bank_account,
							payer_receivable_account: values.payer_receivable_account,
							outlet_credit_account: effective_credit_account(row),
							outlet_fallback_number: values.outlet_fallback_number || null,
							batch_ref: values.batch_ref || null,
							submit: do_submit ? 1 : 0,
						},
					});
					if (res?.ok) ok_list.push(res);
					else failed.push({ company: row.company, error: res?.error || __("Gagal") });
				} catch {
					failed.push({ company: row.company, error: __("Request gagal") });
				}
			}
			frappe.hide_progress();

			const lines = [`<div><b>${__("Berhasil: {0} · Gagal: {1}", [ok_list.length, failed.length])}</b></div>`];
			if (ok_list.length) {
				lines.push(
					`<ul class="mt-2">${ok_list
						.map(
							(x) =>
								`<li><b>${esc(x.company)}</b> (${money(x.amount)}): ` +
								`<a href="/app/journal-entry/${encodeURIComponent(x.payer_je)}" target="_blank">${esc(x.payer_je)}</a> ↔ ` +
								`<a href="/app/journal-entry/${encodeURIComponent(x.outlet_je)}" target="_blank">${esc(x.outlet_je)}</a></li>`
						)
						.join("")}</ul>`
				);
			}
			if (failed.length) {
				lines.push(`<ul class="mt-2 text-danger">${failed.map((f) => `<li><b>${esc(f.company)}</b>: ${esc(f.error)}</li>`).join("")}</ul>`);
			}
			frappe.msgprint({
				title: __("Hasil Jurnal Intercompany"),
				indicator: failed.length ? "orange" : "green",
				message: lines.join(""),
			});
			if (frm) frm.reload_doc();
			if (list_view) list_view.refresh();
		});
	}

	dialog.show();
	load();
}
