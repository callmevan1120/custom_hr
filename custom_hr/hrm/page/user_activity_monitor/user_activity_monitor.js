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

frappe.pages["user-activity-monitor"].on_page_show = function () {
	if (frappe.user_activity_monitor && frappe.route_options) {
		frappe.user_activity_monitor.apply_initial_params();
	}
};

const STREAM_TABS = [
	{ key: "all", label: "Semua" },
	{ key: "errors", label: "Masalah & Peringatan" },
	{ key: "audit", label: "Aktivitas Aplikasi & HP" },
	{ key: "communication", label: "Email, WA & Notifikasi" },
	{ key: "document", label: "Perubahan Dokumen" },
	{ key: "auth", label: "Login & Akun" },
];

const STREAM_LABELS = {
	audit: "Catatan Aktivitas",
	error_log: "Error Server",
	activity: "Login & Sesi",
	access: "Akses & Export",
	version: "Riwayat Ubah Data",
	comment: "Catatan / Komentar",
	email: "Email",
	communication: "Komunikasi",
	notification: "Notifikasi",
	contract_notification: "Pengingat Kontrak",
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
				{ label: __("Absensi"), value: "Attendance" },
				{ label: __("Verifikasi Wajah"), value: "Face" },
				{ label: __("Lokasi / GPS"), value: "Location" },
				{ label: __("Grooming"), value: "Grooming" },
				{ label: __("Laporan Driver"), value: "Driver" },
				{ label: __("Cuti & Izin"), value: "Leave" },
				{ label: __("Lembur"), value: "Overtime" },
				{ label: __("Gaji / Payroll"), value: "Payroll" },
				{ label: __("Login & Akun"), value: "Auth" },
				{ label: __("Dokumen"), value: "Document" },
				{ label: __("Notifikasi & Email"), value: "Communication" },
				{ label: __("Kendala Aplikasi HP"), value: "Client Error" },
				{ label: __("Sistem"), value: "System" },
			],
			change: changed,
		});
		add("level", {
			label: __("Status"),
			fieldtype: "Select",
			options: [
				{ label: __("Semua"), value: "" },
				{ label: __("Masalah (Error)"), value: "Error" },
				{ label: __("Peringatan / Ditolak"), value: "Warning" },
				{ label: __("Berhasil / Info"), value: "Info" },
			],
			change: changed,
		});
		add("source", {
			label: __("Sumber"),
			fieldtype: "Select",
			options: [
				{ label: __("Semua"), value: "" },
				{ label: __("Aplikasi Android"), value: "Android" },
				{ label: __("Aplikasi Web HP"), value: "Mobile PWA" },
				{ label: __("Web Admin (Desk)"), value: "Desk" },
				{ label: __("Integrasi API"), value: "API" },
				{ label: __("Sistem Otomatis"), value: "System" },
			],
			change: changed,
		});
		add("search", {
			label: __("Cari"),
			fieldtype: "Data",
			placeholder: __("Cari kendala (wajah, GPS, koneksi), nama karyawan, dokumen..."),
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
		const routeOpts = frappe.route_options || {};
		frappe.route_options = null;
		const params = { ...frappe.utils.get_query_params(), ...routeOpts };
		if ("user" in params) await this.controls.user.set_value(params.user || "");
		if ("employee" in params) await this.controls.employee.set_value(params.employee || "");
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
			this.meta = message?.meta || {};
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
			{ cls: "", label: __("Total Aktivitas"), val: summary.total || 0, action: () => this.quick_filter("all", "") },
			{ cls: "uam-kpi-error", label: __("Masalah (Error)"), val: summary.error_count || 0, action: () => this.quick_filter("all", "Error") },
			{ cls: "uam-kpi-warn", label: __("Peringatan / Ditolak"), val: summary.warning_count || 0, action: () => this.quick_filter("all", "Warning") },
			{ cls: "uam-kpi-comm", label: __("Email, WA & Notifikasi"), val: summary.communication_count || 0, action: () => this.quick_filter("communication", "") },
			{ cls: "", label: __("Kendala Aplikasi HP"), val: summary.client_event_count || 0, action: () => this.quick_filter("audit", "") },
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
		const trunc = this.meta?.truncated_streams || [];
		const truncHint = trunc.length
			? ` — ${__("Batas {0}/stream tercapai ({1}), persempit tanggal/filter bila perlu", [this.meta?.max_per_stream || 400, trunc.join(", ")])}`
			: "";
		this.$count.text(this.total ? `${__("{0} aktivitas ditemukan", [this.total])}${truncHint}` : "");
		this.paging.render(this.total, this.rows.length > 0);
		if (!this.rows.length) {
			this.$list.html(`<div class="uam-empty">${__("Tidak ada aktivitas atau error pada filter ini.")}</div>`);
			return;
		}
		this.$list.html(
			this.rows
				.map((row, idx) => {
					const plain = row.plain || {};
					const actor = [row.employee_name || row.employee, row.user].filter(Boolean).join(" · ") || "Sistem";
					const ref = [row.reference_doctype, row.reference_name].filter(Boolean).join(": ");
					const detail = row.detail || {};
					const cmeta = detail.client_metadata && typeof detail.client_metadata === "object" ? detail.client_metadata : {};
					const deviceLabel = detail.device_info || cmeta.device || "";
					const levelLabel = plain.level_label || row.level || "Info";
					const catLabel = plain.category_label || row.category || "Sistem";
					const srcLabel = plain.source_label || row.source || "Web Admin";
					const titleText = plain.what || row.summary || row.action || "-";
					const whenAtText = plain.when_at || row.event_time || "";
					const whenText = plain.when_doing || "";
					const isIssue = row.level === "Error" || row.level === "Warning" || Boolean(plain.problem || row.error_message);
					const sublineHtml = isIssue
						? (whenText ? `<div class="uam-context"><strong>${__("Pas ngapain")}:</strong> ${esc(whenText)}</div>` : "")
						: (row.stream === "version" || row.stream === "comment" || row.stream === "notification") && row.summary
							? `<div class="uam-context">${esc(row.summary)}</div>`
							: "";
					const issueHtml = isIssue && (plain.problem || row.error_message)
						? `
							<div class="uam-plain-issue ${row.level === "Warning" ? "uam-plain-issue-warn" : ""}">
								<div><strong>${__("Penyebab")}:</strong> ${esc(plain.problem || row.error_message.slice(0, 260))}</div>
								${plain.hint ? `<div class="uam-plain-hint"><strong>${__("Saran")}:</strong> ${esc(plain.hint)}</div>` : ""}
							</div>
						`
						: "";
					return `
						<div class="uam-row uam-lvl-${esc(row.level || "Info")}" data-idx="${idx}">
							<div class="uam-row-top">
								<div class="uam-badges">
									<span class="uam-badge uam-badge-${esc(row.level || "Info")}">${esc(levelLabel)}</span>
									<span class="uam-badge">${esc(catLabel)}</span>
									<span class="uam-badge uam-badge-stream">${esc(srcLabel)}</span>
								</div>
								<div class="uam-time">${esc(whenAtText)}</div>
							</div>
							<div class="uam-summary">${esc(titleText)}</div>
							${sublineHtml}
							<div class="uam-meta">
								<span><strong>${__("Pengguna")}:</strong> ${esc(actor)}</span>
								${ref ? `<span><strong>${__("Dokumen")}:</strong> ${esc(ref)}</span>` : ""}
								${deviceLabel ? `<span><strong>${__("Perangkat")}:</strong> ${esc(deviceLabel)}</span>` : ""}
							</div>
							${issueHtml}
						</div>
					`;
				})
				.join("")
		);
	}

	open_detail(row) {
		const esc = frappe.utils.escape_html;
		const plain = row.plain || {};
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
		const cmeta = detail.client_metadata && typeof detail.client_metadata === "object" ? detail.client_metadata : {};
		const breadcrumbs = Array.isArray(cmeta.breadcrumbs) ? cmeta.breadcrumbs : [];
		const breadcrumbHtml = breadcrumbs.length
			? `
				<div class="uam-detail-block">
					<h6>${__("Jejak Aktivitas Sebelum Kejadian (Breadcrumbs)")}</h6>
					<pre class="uam-pre">${esc(breadcrumbs.map((b) => `[${b.at || "-"}] ${b.type || ""}: ${b.detail || ""}`).join("\n"))}</pre>
				</div>
			`
			: "";
		const integrityBadge = row.integrity_hash
			? row.integrity_verified === true
				? `<span class="indicator-pill green" style="margin-left:6px;">${__("Terverifikasi")}</span>`
				: row.integrity_verified === false
					? `<span class="indicator-pill red" style="margin-left:6px;">${__("Hash Tidak Cocok")}</span>`
					: ""
			: "";

		const plainCard = `
			<div class="uam-plain-card uam-plain-card-${esc(row.level || "Info")}">
				<div class="uam-plain-card-title">${esc(plain.what || row.summary || row.action || "-")}</div>
				<div class="uam-plain-card-row"><strong>${__("Kapan terjadi")}:</strong> ${esc(plain.when_at || row.event_time || "-")}</div>
				${plain.when_doing ? `<div class="uam-plain-card-row"><strong>${__("Pada saat aktivitas")}:</strong> ${esc(plain.when_doing)}</div>` : ""}
				${plain.problem ? `<div class="uam-plain-card-row"><strong>${__("Penyebab / Detail masalah")}:</strong> ${esc(plain.problem)}</div>` : ""}
				${plain.hint ? `<div class="uam-plain-card-row uam-plain-card-hint"><strong>${__("Saran tindak lanjut")}:</strong> ${esc(plain.hint)}</div>` : ""}
			</div>
		`;

		const html = `
			${plainCard}
			<div class="uam-detail-grid">
				<div class="uam-detail-item"><strong>${__("Waktu")}</strong>${esc(plain.when_at || row.event_time || "-")}</div>
				<div class="uam-detail-item"><strong>${__("Status")}</strong>${esc(plain.level_label || row.level || "-")} (${esc(STREAM_LABELS[row.stream] || row.stream)})</div>
				<div class="uam-detail-item"><strong>${__("Pengguna")}</strong>${esc(row.user || "-")}</div>
				<div class="uam-detail-item"><strong>${__("Karyawan")}</strong>${docLink("Employee", row.employee)} ${row.employee_name ? `(${esc(row.employee_name)})` : ""}</div>
				<div class="uam-detail-item"><strong>${__("Kategori / Aplikasi")}</strong>${esc(plain.category_label || row.category || "-")} / ${esc(plain.source_label || row.source || "-")}</div>
				<div class="uam-detail-item"><strong>${__("Perangkat")}</strong>${esc(detail.device_info || cmeta.device || "-")}</div>
				<div class="uam-detail-item"><strong>${__("Dokumen Terkait")}</strong>${docLink(row.reference_doctype, row.reference_name)}</div>
				<div class="uam-detail-item"><strong>${__("Catatan Log Asli")}</strong>${docLink(row.record_doctype, row.record_name)}</div>
			</div>
			<details class="uam-tech-details">
				<summary>${__("Detail Teknis & Bukti Sistem (untuk Tim IT)")}</summary>
				<div class="uam-tech-body">
					<div class="uam-detail-grid">
						<div class="uam-detail-item"><strong>${__("Aksi / HTTP")}</strong>${esc(row.action || "-")} ${row.http_method ? `(${esc(row.http_method)} ${esc(String(row.http_status || ""))})` : ""}</div>
						<div class="uam-detail-item"><strong>${__("Endpoint / Path")}</strong><code>${esc(detail.request_path || cmeta.url || "-")}</code></div>
						<div class="uam-detail-item"><strong>${__("Sesi Client")}</strong><code>${esc(detail.client_session_id || cmeta.client_session_id || "-")}</code></div>
						<div class="uam-detail-item"><strong>${__("IP Address")}</strong>${esc(row.ip_address || "-")}</div>
						<div class="uam-detail-item"><strong>${__("Durasi")}</strong>${row.duration_ms ? `${esc(String(row.duration_ms))} ms` : "-"}</div>
						<div class="uam-detail-item"><strong>Trace ID</strong><code>${esc(row.trace_id || "-")}</code></div>
						<div class="uam-detail-item"><strong>Request ID</strong><code>${esc(row.request_id || "-")}</code></div>
						${row.integrity_hash ? `<div class="uam-detail-item" style="grid-column:1/-1;"><strong>SHA-256 Integrity Hash</strong><code style="word-break:break-all;">${esc(row.integrity_hash)}</code>${integrityBadge}</div>` : ""}
					</div>
					${jsonBlock(__("Ringkasan Teknis"), row.summary)}
					${jsonBlock(__("Error / Anomali Asli") + (row.error_type ? ` (${row.error_type})` : ""), row.error_message, true)}
					${jsonBlock(__("Response Preview"), detail.response_preview)}
					${breadcrumbHtml}
					${jsonBlock(__("Request Payload (Sanitized)"), detail.request_payload)}
					${jsonBlock(__("Response Summary"), detail.response_summary)}
					${jsonBlock(__("Client Metadata"), detail.client_metadata)}
					${jsonBlock(__("Traceback"), detail.traceback, true)}
					${jsonBlock(__("Version Diff"), detail.version_diff)}
					${jsonBlock(__("Detail Komunikasi / Tambahan"), Object.fromEntries(Object.entries(detail).filter(([k]) => !["request_path", "client_session_id", "client_route", "device_info", "response_preview", "breadcrumbs", "request_payload", "response_summary", "client_metadata", "traceback", "version_diff"].includes(k))))}
				</div>
			</details>
		`;

		const dialog = new frappe.ui.Dialog({
			title: `${__("Detail Aktivitas")} — ${plain.category_label || row.category || row.stream}`,
			size: "extra-large",
			fields: [{ fieldname: "body", fieldtype: "HTML", options: html }],
			primary_action_label: __("Copy Ringkasan Diagnostik"),
			primary_action: () => {
				const snippet = [
					`Kejadian: ${plain.what || row.summary || "-"}`,
					plain.when_doing ? `Saat: ${plain.when_doing}` : "",
					plain.problem ? `Penyebab: ${plain.problem}` : "",
					plain.hint ? `Saran: ${plain.hint}` : "",
					`Waktu: ${row.event_time || "-"}`,
					`User: ${row.user || "-"} (${row.employee || "-"} ${row.employee_name || ""})`.trim(),
					`Level/Stream: ${row.level} / ${row.stream} | Source: ${row.source} | Category: ${row.category}`,
					`Action: ${row.action || "-"} (${row.http_method || ""} ${row.http_status || ""})`,
					`Endpoint: ${detail.request_path || cmeta.url || "-"}`,
					`Device: ${detail.device_info || cmeta.device || "-"} | Session: ${detail.client_session_id || cmeta.client_session_id || "-"}`,
					`Summary: ${row.summary || "-"}`,
					row.error_message ? `Error (${row.error_type || "-"}): ${row.error_message}` : "",
					breadcrumbs.length ? `Breadcrumbs:\n${breadcrumbs.map((b) => `  [${b.at}] ${b.type}: ${b.detail}`).join("\n")}` : "",
					`Trace/Req: ${row.trace_id || "-"} / ${row.request_id || "-"} | Record: ${row.record_doctype || ""}:${row.record_name || ""}`,
				]
					.filter(Boolean)
					.join("\n");
				frappe.utils.copy_to_clipboard(snippet, __("Ringkasan diagnostik disalin"));
			},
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
