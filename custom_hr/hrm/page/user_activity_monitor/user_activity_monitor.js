frappe.pages["user-activity-monitor"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("User Activity Monitor"),
		single_column: true,
	});
	frappe.require("/assets/custom_hr/js/paging_area.js", () => {
		frappe.user_activity_monitor = new UserActivityMonitor(page);
	});
};

const STREAM_TABS = [
	{ key: "all", label: "Semua" },
	{ key: "errors", label: "Error & Anomali" },
	{ key: "audit", label: "Audit Request & Mobile" },
	{ key: "communication", label: "Komunikasi & Notifikasi" },
	{ key: "document", label: "Perubahan Dokumen" },
	{ key: "auth", label: "Login & Auth" },
];

const STREAM_LABELS = {
	audit: "Audit Log",
	error_log: "Server Error Log",
	activity: "Activity Log",
	access: "Access Log",
	version: "Version Diff",
	comment: "Comment",
	email: "Email Queue",
	communication: "Communication",
	notification: "Notification",
	contract_notification: "Contract Reminder",
	whatsapp: "WhatsApp",
};

class UserActivityMonitor {
	constructor(page) {
		this.page = page;
		this.page.main.addClass("uam-page");
		this.rows = [];
		this.total = 0;
		this.stream = "all";
		this.request_seq = 0;
		this.syncing_dates = false;

		this.page.set_secondary_action(__("Refresh"), () => this.load(), "refresh");
		this.page.add_menu_item(__("Export Bukti (CSV)"), () => this.export_evidence("csv"));
		this.page.add_menu_item(__("Export Bukti (JSON + SHA-256)"), () => this.export_evidence("json"));

		this.make_filters();
		this.$kpis = $('<div class="uam-kpis"></div>').appendTo(this.page.main);
		this.make_toolbar();
		this.$list = $('<div class="uam-list"></div>').appendTo(this.page.main);
		this.paging = new custom_hr.PagingArea({
			parent: this.page.main,
			page_length: 50,
			sizes: [25, 50, 100, 200],
			on_change: () => this.load(),
		});

		this.$list.on("click", ".uam-row", (event) => {
			const idx = Number(event.currentTarget.dataset.idx);
			if (this.rows[idx]) this.open_detail(this.rows[idx]);
		});

		this.apply_initial_params();
	}

	make_filters() {
		this.$filters = $('<div class="uam-filters"></div>').appendTo(this.page.main);
		this.controls = {};
		const doc = {};
		const add = (fieldname, df) => {
			const $wrap = $(`<div class="uam-filter uam-f-${fieldname}"></div>`).appendTo(this.$filters);
			const ctrl = frappe.ui.form.make_control({ df: { fieldname, ...df }, parent: $wrap, doc, render_input: true });
			ctrl.refresh();
			this.controls[fieldname] = ctrl;
		};
		const changed = () => this.refresh();

		add("user", { label: __("User"), fieldtype: "Link", options: "User", placeholder: __("Semua user"), change: changed });
		add("employee", { label: __("Employee"), fieldtype: "Link", options: "Employee", placeholder: __("Semua karyawan"), change: changed });
		add("preset", {
			label: __("Periode"),
			fieldtype: "Select",
			options: ["Today", "Yesterday", "Last 7 Days", "Last 30 Days", "Custom"],
			default: "Today",
			change: () => this.apply_preset(this.controls.preset.get_value()),
		});
		add("from_date", { label: __("Dari Tanggal"), fieldtype: "Date", change: () => this.dates_changed() });
		add("to_date", { label: __("Sampai Tanggal"), fieldtype: "Date", change: () => this.dates_changed() });
		add("category", {
			label: __("Kategori"),
			fieldtype: "Select",
			options: [
				{ label: __("Semua"), value: "" },
				"Auth",
				"Attendance",
				"Face",
				"Location",
				"Grooming",
				"Driver",
				"Leave",
				"Overtime",
				"Payroll",
				"Document",
				"Communication",
				"Client Error",
				"System",
			],
			change: changed,
		});
		add("level", {
			label: __("Level"),
			fieldtype: "Select",
			options: [
				{ label: __("Semua"), value: "" },
				{ label: __("Error"), value: "Error" },
				{ label: __("Warning"), value: "Warning" },
				{ label: __("Info"), value: "Info" },
			],
			change: changed,
		});
		add("source", {
			label: __("Sumber"),
			fieldtype: "Select",
			options: [
				{ label: __("Semua"), value: "" },
				"Desk",
				"Mobile PWA",
				"Android",
				"API",
				"System",
			],
			change: changed,
		});
		add("search", {
			label: __("Cari"),
			fieldtype: "Data",
			placeholder: __("Pesan error, endpoint, trace_id, request_id, nama dokumen..."),
		});
		this.controls.search.$input.on("input", frappe.utils.debounce(() => this.refresh(), 400));
	}

	make_toolbar() {
		const $bar = $('<div class="uam-toolbar"></div>').appendTo(this.page.main);
		this.$tabs = $('<div class="uam-tabs"></div>').appendTo($bar);
		this.$count = $('<div class="uam-count"></div>').appendTo($bar);
		for (const tab of STREAM_TABS) {
			$(`<button type="button" class="uam-tab ${tab.key === this.stream ? "active" : ""}" data-stream="${tab.key}">${__(tab.label)}</button>`)
				.appendTo(this.$tabs);
		}
		this.$tabs.on("click", ".uam-tab", (event) => {
			const next = event.currentTarget.dataset.stream;
			if (!next || next === this.stream) return;
			this.stream = next;
			this.$tabs.find(".uam-tab").removeClass("active");
			$(event.currentTarget).addClass("active");
			this.refresh();
		});
	}

	async apply_initial_params() {
		const params = frappe.utils.get_query_params();
		if (params.user) await this.controls.user.set_value(params.user);
		if (params.employee) await this.controls.employee.set_value(params.employee);
		if (params.from_date && params.to_date) {
			this.syncing_dates = true;
			await this.controls.preset.set_value("Custom");
			await this.controls.from_date.set_value(params.from_date);
			await this.controls.to_date.set_value(params.to_date);
			this.syncing_dates = false;
			this.refresh();
			return;
		}
		await this.apply_preset("Today");
		this.refresh();
	}

	async apply_preset(preset) {
		const today = frappe.datetime.get_today();
		const ranges = {
			Today: [today, today],
			Yesterday: [frappe.datetime.add_days(today, -1), frappe.datetime.add_days(today, -1)],
			"Last 7 Days": [frappe.datetime.add_days(today, -6), today],
			"Last 30 Days": [frappe.datetime.add_days(today, -29), today],
		};
		if (!ranges[preset] || this.syncing_dates) return;
		this.syncing_dates = true;
		await this.controls.preset.set_value(preset);
		await this.controls.from_date.set_value(ranges[preset][0]);
		await this.controls.to_date.set_value(ranges[preset][1]);
		this.syncing_dates = false;
		if (this.$list) this.refresh();
	}

	async dates_changed() {
		if (this.syncing_dates) return;
		this.syncing_dates = true;
		await this.controls.preset.set_value("Custom");
		this.syncing_dates = false;
		this.refresh();
	}

	args() {
		const val = (name) => this.controls[name].get_value() || null;
		return {
			user: val("user"),
			employee: val("employee"),
			from_date: val("from_date"),
			to_date: val("to_date"),
			stream: this.stream,
			category: val("category"),
			level: val("level"),
			source: val("source"),
			search: val("search"),
		};
	}

	refresh() {
		if (!this.paging) return;
		this.paging.page_index = 0;
		this.load();
	}

	async load() {
		const seq = ++this.request_seq;
		this.$list.html(`<div class="uam-empty">${__("Memuat timeline aktivitas...")}</div>`);
		this.paging.hide();
		try {
			const { message } = await frappe.call({
				method: "custom_hr.api.user_activity.get_user_activity_timeline",
				type: "GET",
				args: { ...this.args(), start: this.paging.start, page_length: this.paging.page_length },
			});
			if (seq !== this.request_seq) return;
			this.rows = message?.rows || [];
			this.total = message?.total || 0;
			this.render_kpis(message?.summary || {});
			this.render_list();
		} catch (err) {
			if (seq !== this.request_seq) return;
			const msg = err?.message || __("Gagal memuat timeline aktivitas.");
			this.$list.html(`<div class="uam-empty">${frappe.utils.escape_html(msg)}</div>`);
		}
	}

	render_kpis(summary) {
		const cards = [
			{ cls: "", label: __("Total Event"), val: summary.total || 0, action: () => this.quick_filter("all", "") },
			{ cls: "uam-kpi-error", label: __("Error"), val: summary.error_count || 0, action: () => this.quick_filter("all", "Error") },
			{ cls: "uam-kpi-warn", label: __("Warning / Ditolak"), val: summary.warning_count || 0, action: () => this.quick_filter("all", "Warning") },
			{ cls: "uam-kpi-comm", label: __("Komunikasi & Email"), val: summary.communication_count || 0, action: () => this.quick_filter("communication", "") },
			{ cls: "", label: __("Event Client / Mobile"), val: summary.client_event_count || 0, action: () => this.quick_filter("audit", "") },
		];
		this.$kpis.empty();
		for (const card of cards) {
			$(`<div class="uam-kpi ${card.cls}"><div class="uam-kpi-label">${card.label}</div><div class="uam-kpi-val">${card.val}</div></div>`)
				.on("click", card.action)
				.appendTo(this.$kpis);
		}
	}

	async quick_filter(stream, level) {
		this.stream = stream;
		this.$tabs.find(".uam-tab").removeClass("active");
		this.$tabs.find(`.uam-tab[data-stream="${stream}"]`).addClass("active");
		await this.controls.level.set_value(level);
		this.refresh();
	}

	render_list() {
		const esc = frappe.utils.escape_html;
		this.$count.text(this.total ? __("{0} aktivitas ditemukan", [this.total]) : "");
		this.paging.render(this.total, this.rows.length > 0);
		if (!this.rows.length) {
			this.$list.html(`<div class="uam-empty">${__("Tidak ada aktivitas atau error pada filter ini.")}</div>`);
			return;
		}
		this.$list.html(
			this.rows
				.map((row, idx) => {
					const actor = [row.employee_name || row.employee, row.user].filter(Boolean).join(" · ") || "System";
					const ref = [row.reference_doctype, row.reference_name].filter(Boolean).join(": ");
					const statusBadge = row.http_status ? `<span class="uam-badge">HTTP ${esc(String(row.http_status))}</span>` : "";
					const durBadge = row.duration_ms ? `<span class="uam-badge">${esc(String(row.duration_ms))} ms</span>` : "";
					const errHtml = row.error_message
						? `<div class="uam-error-preview">${esc(row.error_message.slice(0, 320))}</div>`
						: "";
					return `
						<div class="uam-row uam-lvl-${esc(row.level || "Info")}" data-idx="${idx}">
							<div class="uam-row-top">
								<div class="uam-badges">
									<span class="uam-badge uam-badge-${esc(row.level || "Info")}">${esc(row.level || "Info")}</span>
									<span class="uam-badge uam-badge-stream">${esc(STREAM_LABELS[row.stream] || row.stream)}</span>
									<span class="uam-badge">${esc(row.category || "System")}</span>
									<span class="uam-badge">${esc(row.source || "Desk")}</span>
									${statusBadge}
									${durBadge}
								</div>
								<div class="uam-time">${esc(row.event_time || "")}</div>
							</div>
							<div class="uam-summary">${esc(row.summary || row.action || "-")}</div>
							<div class="uam-meta">
								<span><strong>${__("User")}:</strong> ${esc(actor)}</span>
								${row.action ? `<span><strong>${__("Aksi")}:</strong> ${esc(row.action)}</span>` : ""}
								${ref ? `<span><strong>${__("Dokumen")}:</strong> ${esc(ref)}</span>` : ""}
								${row.ip_address ? `<span><strong>IP:</strong> ${esc(row.ip_address)}</span>` : ""}
								${row.request_id ? `<span><strong>Req ID:</strong> ${esc(row.request_id)}</span>` : ""}
							</div>
							${errHtml}
						</div>
					`;
				})
				.join("")
		);
	}

	open_detail(row) {
		const esc = frappe.utils.escape_html;
		const docLink = (dt, dn) =>
			dt && dn
				? `<a href="/app/${frappe.router.slug(dt)}/${encodeURIComponent(dn)}" target="_blank">${esc(dt)}: ${esc(dn)}</a>`
				: esc(dt || dn || "-");

		const jsonBlock = (title, value, isErr = false) => {
			if (!value || (typeof value === "object" && !Object.keys(value).length)) return "";
			const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
			return `
				<div class="uam-detail-block">
					<h6>${esc(title)}</h6>
					<pre class="uam-pre ${isErr ? "uam-pre-error" : ""}">${esc(text)}</pre>
				</div>
			`;
		};

		const detail = row.detail || {};
		const html = `
			<div class="uam-detail-grid">
				<div class="uam-detail-item"><strong>${__("Waktu Server")}</strong>${esc(row.event_time || "-")}</div>
				<div class="uam-detail-item"><strong>${__("Level / Stream")}</strong>${esc(row.level)} / ${esc(STREAM_LABELS[row.stream] || row.stream)}</div>
				<div class="uam-detail-item"><strong>${__("User")}</strong>${esc(row.user || "-")}</div>
				<div class="uam-detail-item"><strong>${__("Employee")}</strong>${docLink("Employee", row.employee)} ${row.employee_name ? `(${esc(row.employee_name)})` : ""}</div>
				<div class="uam-detail-item"><strong>${__("Sumber / Kategori")}</strong>${esc(row.source)} / ${esc(row.category)}</div>
				<div class="uam-detail-item"><strong>${__("Aksi / HTTP")}</strong>${esc(row.action || "-")} ${row.http_method ? `(${esc(row.http_method)} ${esc(String(row.http_status || ""))})` : ""}</div>
				<div class="uam-detail-item"><strong>${__("Dokumen Referensi")}</strong>${docLink(row.reference_doctype, row.reference_name)}</div>
				<div class="uam-detail-item"><strong>${__("Record Log Asli")}</strong>${docLink(row.record_doctype, row.record_name)}</div>
				<div class="uam-detail-item"><strong>${__("IP Address")}</strong>${esc(row.ip_address || "-")}</div>
				<div class="uam-detail-item"><strong>${__("Durasi")}</strong>${row.duration_ms ? `${esc(String(row.duration_ms))} ms` : "-"}</div>
				<div class="uam-detail-item"><strong>Trace ID</strong><code>${esc(row.trace_id || "-")}</code></div>
				<div class="uam-detail-item"><strong>Request ID</strong><code>${esc(row.request_id || "-")}</code></div>
				${row.integrity_hash ? `<div class="uam-detail-item" style="grid-column:1/-1;"><strong>SHA-256 Integrity Hash</strong><code style="word-break:break-all;">${esc(row.integrity_hash)}</code></div>` : ""}
			</div>
			${jsonBlock(__("Ringkasan"), row.summary)}
			${jsonBlock(__("Error / Anomali") + (row.error_type ? ` (${row.error_type})` : ""), row.error_message, true)}
			${jsonBlock(__("Request Payload (Sanitized)"), detail.request_payload)}
			${jsonBlock(__("Response Summary"), detail.response_summary)}
			${jsonBlock(__("Client Metadata"), detail.client_metadata)}
			${jsonBlock(__("Traceback"), detail.traceback, true)}
			${jsonBlock(__("Version Diff"), detail.version_diff)}
			${jsonBlock(__("Detail Komunikasi / Tambahan"), Object.fromEntries(Object.entries(detail).filter(([k]) => !["request_payload", "response_summary", "client_metadata", "traceback", "version_diff"].includes(k))))}
		`;

		const dialog = new frappe.ui.Dialog({
			title: `${__("Detail Bukti Aktivitas")} — ${row.category || row.stream}`,
			size: "extra-large",
			fields: [{ fieldname: "body", fieldtype: "HTML", options: html }],
		});
		dialog.show();
	}

	async export_evidence(fmt) {
		try {
			const { message } = await frappe.call({
				method: "custom_hr.api.user_activity.export_user_activity",
				type: "GET",
				args: { ...this.args(), fmt },
			});
			if (!message?.content) return;
			const blob = new Blob([message.content], { type: message.mime || "text/plain;charset=utf-8" });
			const url = URL.createObjectURL(blob);
			const link = document.createElement("a");
			link.href = url;
			link.download = message.filename || `activity-evidence.${fmt}`;
			document.body.appendChild(link);
			link.click();
			link.remove();
			URL.revokeObjectURL(url);
		} catch (err) {
			frappe.msgprint({ title: __("Export Gagal"), message: err?.message || __("Tidak dapat mengekspor bukti aktivitas."), indicator: "red" });
		}
	}
}
