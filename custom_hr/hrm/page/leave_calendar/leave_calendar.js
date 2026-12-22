frappe.pages["leave-calendar"].on_page_load = function (wrapper) {
	wrapper.leave_calendar = new LeaveCalendar(wrapper);
};

class LeaveCalendar {
	constructor(wrapper) {
		this.page = frappe.ui.make_app_page({ parent: wrapper, title: __("Working Calendar"), single_column: true });
		this.month = moment(frappe.datetime.get_today()).startOf("month");
		this.token = 0;
		this.page.main.html(`
			<div class="ac-shell">
				<div class="ac-filters"></div>
				<div class="ac-toolbar">
					<div><h3 class="ac-title"></h3></div>
					<div class="ac-navigation"><button class="btn btn-default btn-sm ac-today">${__("Today")}</button><button class="btn btn-default btn-sm ac-prev" aria-label="${__("Previous month")}">&lsaquo;</button><button class="btn btn-default btn-sm ac-next" aria-label="${__("Next month")}">&rsaquo;</button></div>
				</div>
				<div class="ac-message" role="status" aria-live="polite"></div>
				<div class="ac-legend">${this.badge_types().map(([key, label]) => `<span class="ac-${key}">${label}</span>`).join("")}</div>
				<div class="ac-scroll"><div class="ac-calendar" aria-label="${__("Monthly working calendar")}"></div></div>
			</div>
		`);
		this.filters = {};
		this.companies = [];
		frappe.xcall("custom_hr.api.leave_calendar.approver_companies", {}, "GET").then((companies) => (this.companies = companies)).catch(() => {});
		// Outlets are named after their Company: an approver picks only the companies of their outlets and departments, HR any company.
		const company_query = () => (frappe.user.has_role(["HR Manager", "HR User", "System Manager"]) ? {} : { filters: { name: ["in", this.companies] } });
		for (const df of [
			{ fieldname: "employee", fieldtype: "Link", options: "Employee", label: __("Employee") },
			{ fieldname: "company", fieldtype: "Link", options: "Company", label: __("Company"), get_query: company_query },
			{ fieldname: "department", fieldtype: "Link", options: "Department", label: __("Department"), get_query: () => ({ filters: this.filters.company.get_value() ? { company: this.filters.company.get_value() } : {} }) },
		]) {
			this.filters[df.fieldname] = frappe.ui.form.make_control({ parent: this.page.main.find(".ac-filters"), df: { ...df, change: () => this.load() }, render_input: true });
		}
		this.page.set_secondary_action(__("Refresh"), () => this.load(), "refresh");
		this.page.main.on("click", ".ac-prev", () => { this.month.subtract(1, "month"); this.load(); });
		this.page.main.on("click", ".ac-next", () => { this.month.add(1, "month"); this.load(); });
		this.page.main.on("click", ".ac-today", () => { this.month = moment(frappe.datetime.get_today()).startOf("month"); this.load(); });
		this.page.main.on("click", ".ac-day-button", (event) => this.open_day(event.currentTarget.dataset.date));
		this.page.main.on("click", ".ac-badge", (event) => {
			const { date, kind, status } = event.currentTarget.dataset;
			const tab_status = { overtime_request: "leave_request", approved_overtime: "approved_leave" }[status] || status;
			this.open_day(date, kind || null, tab_status && tab_status !== "overtime" ? tab_status : null);
		});
		this.page.main.on("click", ".ac-retry", () => this.load());
		this.load();
	}

	args() {
		return Object.fromEntries(Object.entries(this.filters).map(([key, control]) => [key, control.get_value() || null]));
	}

	leave_types() {
		return [["leave_request", __("Leave Request")], ["approved_leave", __("Leave")], ["rejected", __("Rejected")], ["cancelled", __("Cancelled")]];
	}

	overtime_types() {
		return [["overtime_request", __("Overtime Request")], ["approved_overtime", __("Overtime")]];
	}

	// Every badge on a day: the leave statuses, then overtime request & approved overtime (one count per employee).
	badge_types() {
		return [
			...this.leave_types().map(([key, label]) => [key, label, key === "rejected" || key === "cancelled" ? "" : "leave"]),
			...this.overtime_types().map(([key, label]) => [key, label, "overtime"]),
		];
	}

	async request(start, end, extra = {}) {
		const response = await frappe.call({ method: "custom_hr.api.leave_calendar.get_leave_calendar", type: "GET", args: { ...this.args(), start_date: start, end_date: end, ...extra } });
		return response.message;
	}

	async load() {
		const token = ++this.token;
		const first = this.month.clone().startOf("month").day(0);
		const last = first.clone().add(41, "days");
		this.page.main.find(".ac-title").text(this.month.format("MMMM YYYY"));
		this.page.main.find(".ac-message").text(__("Loading requests..."));
		this.page.main.find(".ac-calendar").html(`<div class="ac-loading"><span class="ac-spinner" aria-hidden="true"></span>${__("Preparing working calendar...")}</div>`);
		try {
			const response = await frappe.call({ method: "custom_hr.api.leave_calendar.get_leave_counts", type: "GET", args: { ...this.args(), start_date: first.format("YYYY-MM-DD"), end_date: last.format("YYYY-MM-DD") } });
			const data = response.message;
			if (token !== this.token) return;
			this.render(first, data.counts);
			this.page.main.find(".ac-message").text(data.total ? __("{0} requests in this range.", [data.total]) : __("There are no requests you can view in this range."));
		} catch {
			if (token === this.token) {
				this.page.main.find(".ac-message").text(__("The calendar could not be loaded."));
				this.page.main.find(".ac-calendar").html(`<div class="ac-loading ac-load-error"><strong>${__("Calendar unavailable")}</strong><span>${__("Check your connection and try again.")}</span><button class="btn btn-default btn-sm ac-retry">${__("Try again")}</button></div>`);
			}
		}
	}

	render(first, counts) {
		const escape = frappe.utils.escape_html;
		let html = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map(day => `<div class="ac-weekday">${__(day)}</div>`).join("");
		const today = frappe.datetime.get_today();
		for (let index = 0; index < 42; index++) {
			const day = first.clone().add(index, "days");
			const date = day.format("YYYY-MM-DD");
			const values = counts[date] || {};
			html += `<div class="ac-day ${day.month() !== this.month.month() ? "ac-outside" : ""} ${date === today ? "ac-current" : ""} ${[0, 6].includes(index % 7) ? "ac-weekend" : ""}">
				<button class="ac-day-button" data-date="${date}" aria-label="${escape(day.format("dddd, DD MMMM YYYY"))}" ${date === today ? 'aria-current="date"' : ""}><span class="ac-date-number">${day.date()}</span>${date === today ? `<small>${__("Today")}</small>` : ""}</button>`;
			for (const [status, label, kind] of this.badge_types()) {
				if (values[status]) html += `<button class="ac-badge ac-${status}" data-date="${date}" data-kind="${kind}" data-status="${status}" aria-label="${escape(label)} (${Number(values[status])})"><span class="ac-badge-label">${escape(label)}</span><span class="ac-badge-count">${Number(values[status])}</span></button>`;
			}
			html += "</div>";
		}
		this.page.main.find(".ac-calendar").html(html);
	}

	open_day(date, kind = null, status = null) {
		const dialog = new frappe.ui.Dialog({ title: __("Leave, Permission & Overtime — {0}", [frappe.datetime.str_to_user(date)]), size: "extra-large", fields: [{ fieldname: "body", fieldtype: "HTML" }] });
		dialog.approval_date = date;
		dialog.approval_kind = kind;
		dialog.approval_status = status;
		dialog.approval_filters = this.args();
		const body = dialog.fields_dict.body.$wrapper;
		body.on("click", ".ac-status-tab", (event) => {
			dialog.approval_status = event.currentTarget.dataset.status || null;
			this.render_day(dialog);
		});
		body.on("click", ".ac-open", (event) => {
			const item = dialog.approval_items[Number(event.currentTarget.dataset.index)];
			frappe.set_route("Form", item.doctype, item.name);
			dialog.hide();
		});
		body.on("click", ".ac-decision", (event) => {
			const button = event.currentTarget;
			const item = dialog.approval_items[Number(button.dataset.index)];
			const action = item.actions[Number(button.dataset.action)];
			const person = item.employees[0];
			const note = item.kind === "leave" && item.from_date !== item.to_date ? __("The decision applies to the whole date range of this request.") : "";
			frappe.confirm(__("{0} request from {1} ({2})?", [action.kind === "approve" ? __("Approve") : __("Reject"), frappe.utils.escape_html(person.employee_name), frappe.utils.escape_html(item.name)]) + " " + note, () => this.decide(dialog, item, action));
		});
		body.on("click", ".ac-attachment", (event) => {
			const button = event.currentTarget;
			const item = dialog.approval_items?.[Number(button.dataset.index)];
			const attachment = item?.attachments?.[Number(button.dataset.att)];
			if (attachment) this.open_attachment(attachment, item);
		});
		body.on("click", ".ac-time", (event) => this.open_time_editor(dialog, event.currentTarget));
		// Enter or leaving the field saves; Esc puts the text back.
		body.on("focusout", ".ac-hours", (event) => this.save_time(dialog, event.currentTarget.closest(".ac-time-wrap")));
		body.on("keydown", ".ac-hours", (event) => {
			const wrap = event.currentTarget.closest(".ac-time-wrap");
			if (event.key === "Enter") { event.preventDefault(); this.save_time(dialog, wrap); }
			if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); wrap.dataset.done = "1"; this.load_day(dialog); }
		});
		dialog.show();
		this.load_day(dialog);
	}

	submitted_at_html(item) {
		if (!item?.creation) return "";
		const formatted = frappe.datetime?.str_to_user ? frappe.datetime.str_to_user(item.creation) : String(item.creation).slice(0, 16);
		return `<span class="text-muted ac-submitted">${__("Submitted")}: ${frappe.utils.escape_html(formatted)}</span>`;
	}

	balance_html(item) {
		// null = leave without pay (no entitlement); undefined = server sent no balance
		if (item.leave_balance === undefined) return "";
		if (item.leave_balance === null) return `<div class="ac-subline ac-balance text-muted">${__("No entitlement (leave without pay)")}</div>`;
		const over = item.exceeds_balance ? ` · ${__("request exceeds remaining balance")}` : "";
		return `<div class="ac-subline ac-balance${item.exceeds_balance ? " ac-over" : ""}">${__("Remaining balance")}: <b>${Number(item.leave_balance)}</b> ${__("days")}${over}</div>`;
	}

	safe_url(url) {
		const value = String(url || "").trim();
		return value.startsWith("/") || /^https?:\/\//i.test(value) ? value : "";
	}

	attachments_html(item, index) {
		const files = (item.attachments || []).filter(att => this.safe_url(att?.file_url));
		if (!files.length) return "";
		const escape = value => frappe.utils.escape_html(String(value || ""));
		return `<div class="ac-attachments">${files.map((att, attIndex) => `<button type="button" class="btn btn-xs btn-default ac-attachment" data-index="${index}" data-att="${attIndex}" title="${escape(att.file_name)}">${escape(att.file_name || __("Attachment"))}</button>`).join("")}</div>`;
	}

	open_attachment(att, item) {
		const url = this.safe_url(att?.file_url);
		if (!url) return;
		const escape = value => frappe.utils.escape_html(String(value || ""));
		const label = att.file_name || __("Attachment");
		const owner = item?.employees?.[0]?.employee_name || item?.name || "";
		const isPdf = !att.is_image && /\.pdf($|\?)/i.test(url);
		const preview = new frappe.ui.Dialog({
			title: owner ? `${owner} · ${label}` : label,
			size: "large",
			fields: [{ fieldname: "preview", fieldtype: "HTML" }],
			primary_action_label: __("Open in New Tab"),
			primary_action: () => window.open(url, "_blank", "noopener,noreferrer"),
		});
		const html = att.is_image
			? `<div class="ac-attachment-preview"><img src="${escape(url)}" alt="${escape(label)}"></div>`
			: isPdf
				? `<div class="ac-attachment-preview"><iframe src="${escape(url)}" title="${escape(label)}"></iframe></div>`
				: `<div class="ac-attachment-empty"><p>${escape(label)}</p><a class="btn btn-default btn-sm" href="${escape(url)}" target="_blank" rel="noopener noreferrer">${__("Open File")}</a></div>`;
		preview.fields_dict.preview.$wrapper.html(html);
		preview.show();
	}

	status_groups() {
		return [
			["leave_request", __("Pending")],
			["approved_leave", __("Approved")],
			["rejected", __("Rejected")],
			["cancelled", __("Cancelled")],
		];
	}

	item_status_key(item) {
		if (item.kind === "overtime") {
			const mapped = { overtime_request: "leave_request", approved_overtime: "approved_leave", rejected: "rejected", cancelled: "cancelled" }[item.calendar_status];
			return mapped || this.overtime_tone(item.status);
		}
		return item.calendar_status || "leave_request";
	}

	overtime_badge(item) {
		const key = item.calendar_status || ({ approved_leave: "approved_overtime", rejected: "rejected", cancelled: "cancelled" }[this.overtime_tone(item.status)] || "overtime_request");
		if (key === "approved_overtime") return ["approved_overtime", __("Overtime")];
		if (key === "rejected") return ["rejected", __("Overtime")];
		if (key === "cancelled") return ["cancelled", __("Overtime")];
		return ["overtime_request", __("Overtime Request")];
	}

	row_html(item, index) {
		const escape = value => frappe.utils.escape_html(String(value || ""));
		const person = item.employees[0];
		const [status, label] = item.kind === "overtime" ? this.overtime_badge(item) : this.leave_types().find(([key]) => key === item.calendar_status) || this.leave_types()[0];
		return `<tr><td><strong>${escape(person.employee_name)}</strong><small class="text-muted ac-subline">${escape(person.employee)}</small>${item.company ? `<small class="text-muted ac-subline">${escape(item.company)}</small>` : ""}</td>
			<td><span class="ac-kind ac-${status}">${escape(label)}</span> ${this.details_html(item, index)} ${item.from_date !== item.to_date ? `<small class="text-muted">(${escape(item.from_date)} – ${escape(item.to_date)})</small>` : ""}
			<div class="ac-subline"><button class="btn btn-link ac-open" data-index="${index}">${escape(item.name)}</button>${this.submitted_at_html(item)}</div>${this.balance_html(item)}${item.description ? `<div class="ac-reason">${escape(item.description)}</div>` : ""}${this.attachments_html(item, index)}</td>
			<td><span class="ac-stage ac-${item.kind === "overtime" ? this.overtime_tone(item.status) : status}">${escape(item.status)}</span></td>
			<td><div class="ac-request-actions">${item.actions.length ? item.actions.map((action, actionIndex) => `<button class="btn btn-xs ${action.kind === "approve" ? "btn-primary" : "btn-danger"} ac-decision" data-index="${index}" data-action="${actionIndex}" title="${escape(action.next_state)}">${action.kind === "approve" ? __("Approve") : __("Reject")}</button>`).join("") : `<span class="text-muted">${__("View only")}</span>`}</div></td></tr>`;
	}

	render_day(dialog, { scroll_top = 0 } = {}) {
		const body = dialog.fields_dict.body.$wrapper;
		const items = dialog.approval_items || [];
		if (!items.length) { body.text(__("There are no requests you can view on this date.")); return; }

		const escape = value => frappe.utils.escape_html(String(value || ""));
		const buckets = new Map(this.status_groups().map(([key, label]) => [key, { key, label, rows: [] }]));
		items.forEach((item, index) => {
			const key = this.item_status_key(item);
			const group = buckets.get(key) || buckets.get("leave_request");
			group.rows.push({ item, index });
		});
		const non_empty = [...buckets.values()].filter(group => group.rows.length > 0);
		if (dialog.approval_status && !non_empty.some(group => group.key === dialog.approval_status)) {
			dialog.approval_status = null;
		}

		let html = "";
		if (non_empty.length > 1) {
			const active = dialog.approval_status || "";
			html += `<div class="ac-status-tabs" role="tablist">`;
			html += `<button type="button" class="ac-status-tab ac-status-tab-all${!active ? " is-active" : ""}" data-status="" role="tab" aria-selected="${!active}">${__("All")} <span class="ac-tab-count">${items.length}</span></button>`;
			for (const group of non_empty) {
				const is_active = active === group.key;
				html += `<button type="button" class="ac-status-tab ac-${group.key}${is_active ? " is-active" : ""}" data-status="${group.key}" role="tab" aria-selected="${is_active}">${escape(group.label)} <span class="ac-tab-count">${group.rows.length}</span></button>`;
			}
			html += `</div>`;
		}

		const visible = dialog.approval_status ? non_empty.filter(group => group.key === dialog.approval_status) : non_empty;
		const show_headers = visible.length > 1;
		html += `<div class="ac-table-scroll"><table class="table ac-table"><thead><tr><th>${__("Employee")}</th><th>${__("Leave / Permission / Overtime")}</th><th>${__("Status")}</th><th>${__("Action")}</th></tr></thead><tbody>`;
		for (const group of visible) {
			if (show_headers) {
				html += `<tr class="ac-group-row"><td colspan="4"><span class="ac-group-pill ac-${group.key}">${escape(group.label)}</span><span class="ac-group-count">${group.rows.length}</span></td></tr>`;
			}
			for (const { item, index } of group.rows) {
				html += this.row_html(item, index);
			}
		}
		body.html(html + "</tbody></table></div>");
		if (scroll_top > 0) {
			const scroller = body.find?.(".ac-table-scroll")?.[0];
			if (scroller) {
				scroller.scrollTop = scroll_top;
				if (typeof requestAnimationFrame === "function") {
					requestAnimationFrame(() => { scroller.scrollTop = scroll_top; });
				}
			}
		}
	}

	async load_day(dialog) {
		const body = dialog.fields_dict.body.$wrapper;
		const token = dialog.leave_load_token = (dialog.leave_load_token || 0) + 1;
		const existing_scroller = body.find?.(".ac-table-scroll")?.[0];
		const scroll_top = existing_scroller ? Number(existing_scroller.scrollTop || 0) : 0;
		if (!existing_scroller) {
			body.text(__("Loading requests..."));
		}
		try {
			const data = await this.request(dialog.approval_date, dialog.approval_date, { ...dialog.approval_filters, kind: dialog.approval_kind || null });
			if (token !== dialog.leave_load_token) return;
			dialog.approval_items = data.items;
			this.render_day(dialog, { scroll_top });
		} catch {
			if (token === dialog.leave_load_token) body.text(__("Failed to load requests. Close and reopen this date."));
		}
	}

	// Overtime stages reuse the leave colours: pending, approved, rejected, cancelled.
	overtime_tone(status) {
		return { Disetujui: "approved_leave", Ditolak: "rejected", Dibatalkan: "cancelled" }[status] || "leave_request";
	}

	// HRD uses H.MM notation for overtime hours (e.g. 2 jam 30 menit -> "2.30", 2 jam -> "2").
	format_hmm(hours) {
		const total_minutes = Math.round(Number(hours || 0) * 60);
		if (!(total_minutes > 0)) return "0";
		const h = Math.floor(total_minutes / 60);
		const m = total_minutes % 60;
		return m ? `${h}.${String(m).padStart(2, "0")}` : String(h);
	}

	parse_hmm(value) {
		const raw = String(value ?? "").trim().replace(",", ".");
		if (!raw) return null;
		const match = raw.match(/^(\d+)(?:[.:](\d{1,2}))?$/);
		if (!match) return null;
		const h = Number(match[1]);
		const m = match[2] !== undefined ? Number(match[2].padEnd(2, "0")) : 0;
		if (m >= 60) return null;
		const decimal = h + m / 60;
		if (!(decimal > 0 && decimal < 24)) return null;
		return { raw: m ? `${h}.${String(m).padStart(2, "0")}` : String(h), decimal };
	}

	// The total hours read as plain text; for the current approver a click turns them into an input.
	// Only the total changes: the end time follows from the start on the server.
	details_html(item, index) {
		const escape = value => frappe.utils.escape_html(String(value || ""));
		const editable = item.can_edit_hours ?? Boolean(item.actions?.length);
		if (item.kind !== "overtime" || !editable || !item.start_time || !item.end_time || item.planned_hours == null) return escape(item.details);
		const span = `${item.start_time.slice(0, 5)} – ${item.end_time.slice(0, 5)}`;
		const label = this.format_hmm(item.planned_hours);
		return `${escape(span)} (<span class="ac-time-wrap" data-index="${index}"><button type="button" class="ac-time" title="${__("Click to change the total hours (format jam.menit, mis. 2.30 = 2 jam 30 menit)")}">${escape(label)}</button></span> ${__("hours")})`;
	}

	open_time_editor(dialog, button) {
		if (dialog.approval_busy) return;
		const wrap = button.closest(".ac-time-wrap");
		const item = dialog.approval_items[Number(wrap.dataset.index)];
		const current = this.format_hmm(item.planned_hours);
		const shared = item.employee_count > 1 ? `<small class="text-muted ac-subline">${__("The new hours apply to all {0} employees on {1}.", [item.employee_count, frappe.utils.escape_html(item.name)])}</small>` : "";
		const hint = `<small class="text-muted ac-subline">${__("Format jam.menit (mis. 2.30 = 2 jam 30 menit)")}</small>`;
		wrap.innerHTML = `<input type="text" inputmode="decimal" class="ac-hours" value="${frappe.utils.escape_html(current)}" placeholder="2.30" aria-label="${__("Total hours")}">${hint}${shared}`;
		wrap.querySelector(".ac-hours").focus();
	}

	async save_time(dialog, wrap) {
		// done: Enter already saved (the following blur must not save again) or Esc cancelled
		if (dialog.approval_busy || !wrap || wrap.dataset.done) return;
		wrap.dataset.done = "1";
		const item = dialog.approval_items[Number(wrap.dataset.index)];
		const parsed = this.parse_hmm(wrap.querySelector(".ac-hours")?.value);
		const editable = item?.can_edit_hours ?? Boolean(item?.actions?.length);
		if (item?.kind !== "overtime" || !editable || !parsed || parsed.raw === this.format_hmm(item.planned_hours)) {
			await this.load_day(dialog); // nothing to save: back to the plain text
			return;
		}
		dialog.approval_busy = true;
		try {
			await frappe.call({ method: "custom_hr.api.leave_calendar.update_overtime_hours", type: "POST", args: { name: item.name, hours: parsed.raw, modified: item.modified } });
			frappe.show_alert({ message: __("Overtime hours updated."), indicator: "green" });
		} catch {
			frappe.show_alert({ message: __("Hours not updated. Check the error message and the latest list."), indicator: "red" });
		} finally {
			dialog.approval_busy = false;
			await Promise.allSettled([this.load_day(dialog), this.load()]);
		}
	}

	async decide(dialog, item, action) {
		if (dialog.approval_busy) return;
		if (!action || !item.actions.some(allowed => allowed.action === action.action)) return;
		dialog.approval_busy = true;
		dialog.fields_dict.body.$wrapper.find(".ac-decision").prop("disabled", true);
		try {
			await frappe.call({ method: "custom_hr.api.leave_calendar.decide_approval", type: "POST", args: { doctype: item.doctype, name: item.name, action: action.action, modified: item.modified, employee: item.employee || item.employees[0].employee } });
			frappe.show_alert({ message: __("Request processed successfully."), indicator: "green" });
		} catch {
			frappe.show_alert({ message: __("Request not processed. Check the error message and the latest list."), indicator: "red" });
		} finally {
			dialog.approval_busy = false;
			await Promise.allSettled([this.load_day(dialog), this.load()]);
		}
	}
}
