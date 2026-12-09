// Frappe's Export dialog pre-checks only the mandatory fields and has no setting for it.
// Pre-check the columns HR normally exports from Attendance instead.
const ATTENDANCE_EXPORT_DEFAULTS = [
	"employee",
	"employee_name",
	"working_duration",
	"status",
	"leave_type",
	"attendance_date",
	"company",
	"shift",
	"in_time",
	"out_time",
	"late_entry_duration",
	"early_exit_duration",
	"grooming_review_status",
	"nail_review_status",
];

// The Employee Name box is the title-field filter, which cannot be switched off in the field settings.
function hide_employee_name_filter(list_view) {
	const field = list_view.page.fields_dict.employee_name;
	if (field) $(field.wrapper).hide();
}

// The standard Attendance Date filter is a single day; swap it for a from/to range.
function use_date_range(list_view) {
	const single = list_view.page.fields_dict.attendance_date;
	if (!single || single.df.fieldtype === "DateRange") return;
	const range = list_view.page.add_field(
		{
			fieldtype: "DateRange",
			fieldname: "attendance_date",
			label: __("Attendance Date"),
			condition: "Between",
			onchange: () => list_view.filter_area.debounced_refresh_list_view(),
			is_filter: 1,
		},
		list_view.filter_area.standard_filters_wrapper
	);
	// A single date coming from a link or the URL becomes a one-day range. The list sets match_type "="
	// right before filling a standard filter, which would turn the range into an equality filter.
	const set_value = range.set_value.bind(range);
	range.set_value = (value) => {
		range.df.match_type = "Between";
		return set_value(typeof value === "string" && value ? [value, value] : value);
	};
	$(range.wrapper).insertBefore(single.wrapper);
	$(single.wrapper).remove();
}

function can_bulk_correct_attendance() {
	return (
		frappe.user.has_role("HR Manager") ||
		frappe.user.has_role("HR User") ||
		frappe.user.has_role("System Manager")
	);
}

function render_bulk_preview_html(res) {
	const count = res?.count || 0;
	if (!count) {
		return `<div class="text-muted" style="padding: 8px 0;">${__("Tidak ada dokumen Attendance (Submitted) yang cocok dengan target.")}</div>`;
	}
	const leaveNote = res.leave_linked_count
		? `<div class="text-warning" style="margin-bottom: 6px; font-size: 12px;">${__(
				"{0} dokumen terhubung ke Leave Application dan akan otomatis dilewati.",
				[res.leave_linked_count]
		  )}</div>`
		: "";
	const rowsHtml = (res.sample || [])
		.map((r) => {
			const org = frappe.utils.escape_html(r.outlet || r.department || "-");
			return `<tr>
				<td>${frappe.utils.escape_html(frappe.datetime.str_to_user(r.attendance_date))}</td>
				<td>${frappe.utils.escape_html(r.employee_name || r.employee)}</td>
				<td>${org}</td>
				<td><b>${frappe.utils.escape_html(r.status)}</b></td>
			</tr>`;
		})
		.join("");
	const extra =
		count > (res.sample || []).length
			? `<div class="text-muted" style="font-size: 11px; margin-top: 4px;">${__(
					"Menampilkan {0} dari {1} dokumen.",
					[(res.sample || []).length, count]
			  )}</div>`
			: "";
	return `
		<div style="margin-top: 6px;">
			<div style="margin-bottom: 6px;"><b>${__("Ditemukan {0} dokumen Attendance (Submitted)", [count])}</b></div>
			${leaveNote}
			<table class="table table-bordered table-sm" style="margin-bottom: 0; font-size: 12px;">
				<thead>
					<tr>
						<th>${__("Tanggal")}</th>
						<th>${__("Karyawan")}</th>
						<th>${__("Dept / Outlet")}</th>
						<th>${__("Status")}</th>
					</tr>
				</thead>
				<tbody>${rowsHtml}</tbody>
			</table>
			${extra}
		</div>
	`;
}

function open_bulk_correction_dialog(list_view, selected_names = []) {
	const has_selected = selected_names.length > 0;
	const ACTION_CANCEL_LABEL = "Batalkan Absent / Kehadiran (Hari Libur / Off)";
	const ACTION_CHANGE_LABEL = "Ubah Status Kehadiran";
	const MODE_SELECTED = "Baris yang Dicentang";
	const MODE_FILTER = "Berdasarkan Filter";

	const dialog = new frappe.ui.Dialog({
		title: __("Koreksi Kehadiran Massal"),
		size: "large",
		fields: [
			{
				fieldname: "target_mode",
				label: __("Target Dokumen"),
				fieldtype: "Select",
				options: has_selected ? `${MODE_SELECTED}\n${MODE_FILTER}` : MODE_FILTER,
				default: has_selected ? MODE_SELECTED : MODE_FILTER,
				reqd: 1,
				read_only: has_selected ? 0 : 1,
			},
			{
				fieldname: "selected_info",
				fieldtype: "HTML",
				depends_on: `eval:doc.target_mode === "${MODE_SELECTED}"`,
				options: `<div class="text-muted" style="margin-bottom: 8px;">${__(
					"Dokumen terpilih di daftar: <b>{0}</b> baris (hanya dokumen Submitted yang akan diproses).",
					[selected_names.length]
				)}</div>`,
			},
			{
				fieldname: "filter_section",
				fieldtype: "Section Break",
				label: __("Filter Attendance (Submitted)"),
				depends_on: `eval:doc.target_mode === "${MODE_FILTER}"`,
			},
			{
				fieldname: "from_date",
				label: __("Dari Tanggal"),
				fieldtype: "Date",
				default: frappe.datetime.get_today(),
				mandatory_depends_on: `eval:doc.target_mode === "${MODE_FILTER}" && !doc.employee`,
			},
			{
				fieldname: "to_date",
				label: __("Sampai Tanggal"),
				fieldtype: "Date",
				default: frappe.datetime.get_today(),
				mandatory_depends_on: `eval:doc.target_mode === "${MODE_FILTER}" && !doc.employee`,
			},
			{
				fieldname: "current_status",
				label: __("Status Saat Ini"),
				fieldtype: "Select",
				options: "\nAbsent\nPresent\nHalf Day\nOn Leave",
				default: "Absent",
			},
			{ fieldtype: "Column Break" },
			{
				fieldname: "company",
				label: __("Company"),
				fieldtype: "Link",
				options: "Company",
			},
			{
				fieldname: "department",
				label: __("Department"),
				fieldtype: "Link",
				options: "Department",
			},
			{
				fieldname: "outlet",
				label: __("Outlet"),
				fieldtype: "Link",
				options: "Outlet",
			},
			{
				fieldname: "employee",
				label: __("Employee"),
				fieldtype: "Link",
				options: "Employee",
			},
			{
				fieldname: "preview_section",
				fieldtype: "Section Break",
				label: __("Pratinjau Target"),
			},
			{
				fieldname: "btn_preview",
				label: __("Cek Pratinjau Target"),
				fieldtype: "Button",
				click: () => load_preview(),
			},
			{
				fieldname: "preview_html",
				fieldtype: "HTML",
			},
			{
				fieldname: "action_section",
				fieldtype: "Section Break",
				label: __("Aksi Koreksi"),
			},
			{
				fieldname: "action_label",
				label: __("Jenis Koreksi"),
				fieldtype: "Select",
				options: `${ACTION_CANCEL_LABEL}\n${ACTION_CHANGE_LABEL}`,
				default: ACTION_CANCEL_LABEL,
				reqd: 1,
				description: __(
					"Membatalkan Absent akan mencegah auto-absent menandai ulang tanggal tersebut."
				),
			},
			{
				fieldname: "new_status",
				label: __("Status Baru"),
				fieldtype: "Select",
				options: "Present\nAbsent\nHalf Day\nOn Leave",
				default: "Present",
				depends_on: `eval:doc.action_label === "${ACTION_CHANGE_LABEL}"`,
				mandatory_depends_on: `eval:doc.action_label === "${ACTION_CHANGE_LABEL}"`,
			},
			{
				fieldname: "leave_type",
				label: __("Leave Type"),
				fieldtype: "Link",
				options: "Leave Type",
				depends_on: `eval:doc.action_label === "${ACTION_CHANGE_LABEL}" && (doc.new_status === "On Leave" || doc.new_status === "Half Day")`,
				mandatory_depends_on: `eval:doc.action_label === "${ACTION_CHANGE_LABEL}" && doc.new_status === "On Leave"`,
			},
			{
				fieldname: "clear_penalties",
				label: __("Hapus tanda Telat / Pulang Cepat / Tidak OUT"),
				fieldtype: "Check",
				default: 1,
				depends_on: `eval:doc.action_label === "${ACTION_CHANGE_LABEL}" && (doc.new_status === "Present" || doc.new_status === "Half Day")`,
			},
			{
				fieldname: "reason",
				label: __("Alasan Koreksi"),
				fieldtype: "Small Text",
				reqd: 1,
				placeholder: __("Contoh: Perubahan jadwal hari libur Department"),
			},
		],
		primary_action_label: __("Proses Koreksi"),
		primary_action(values) {
			const action = values.action_label === ACTION_CANCEL_LABEL ? "cancel" : "change_status";
			const target_args = build_target_args(values);
			if (!target_args) return;

			frappe.call({
				method: "custom_hr.services.attendance_bulk_correction.preview_bulk_correction",
				args: target_args,
				freeze: true,
				callback(pr) {
					const preview = pr?.message || {};
					dialog.fields_dict.preview_html.$wrapper.html(render_bulk_preview_html(preview));
					if (!preview.count) {
						frappe.msgprint(__("Tidak ada dokumen Attendance yang cocok untuk dikoreksi."));
						return;
					}
					const confirmMsg =
						action === "cancel"
							? __("Yakin ingin membatalkan {0} dokumen Attendance?", [preview.count])
							: __("Yakin ingin mengubah status {0} dokumen Attendance menjadi {1}?", [
									preview.count,
									frappe.utils.escape_html(values.new_status),
							  ]);

					frappe.confirm(confirmMsg, () => {
						frappe.call({
							method: "custom_hr.services.attendance_bulk_correction.apply_bulk_correction",
							args: {
								...target_args,
								action,
								reason: values.reason,
								new_status: action === "change_status" ? values.new_status : null,
								leave_type: action === "change_status" ? values.leave_type || null : null,
								clear_penalties: values.clear_penalties ? 1 : 0,
							},
							freeze: true,
							freeze_message: __("Memproses koreksi kehadiran massal..."),
							callback(r) {
								dialog.hide();
								const res = r?.message || {};
								let msg = __(
									"Total Target: {0}<br>Berhasil Diproses: <b>{1}</b><br>Dilewati: {2}<br>Gagal: {3}",
									[res.total || 0, res.processed || 0, res.skipped || 0, res.errors || 0]
								);
								if (res.skipped_leave) {
									msg += `<br><small>${__("{0} dokumen dilewati karena terhubung ke Leave Application.", [res.skipped_leave])}</small>`;
								}
								if (res.error_details && res.error_details.length) {
									msg += `<hr><ul style="padding-left: 16px; font-size: 12px;">${res.error_details
										.map((e) => `<li>${frappe.utils.escape_html(e)}</li>`)
										.join("")}</ul>`;
								}
								frappe.msgprint({
									title: __("Koreksi Kehadiran Selesai"),
									indicator: res.errors ? "orange" : "green",
									message: msg,
								});
								list_view.refresh();
							},
						});
					});
				},
			});
		},
	});

	function build_target_args(values) {
		if (values.target_mode === MODE_SELECTED) {
			return { attendance_names: JSON.stringify(selected_names) };
		}
		if (!values.from_date && !values.to_date && !values.employee) {
			frappe.msgprint(__("Isi minimal Dari Tanggal / Sampai Tanggal atau pilih Employee."));
			return null;
		}
		return {
			from_date: values.from_date || null,
			to_date: values.to_date || null,
			company: values.company || null,
			department: values.department || null,
			outlet: values.outlet || null,
			employee: values.employee || null,
			current_status: values.current_status || null,
		};
	}

	function load_preview() {
		const values = dialog.get_values(true);
		const args = build_target_args(values);
		if (!args) return;
		dialog.fields_dict.preview_html.$wrapper.html(
			`<div class="text-muted">${__("Memuat pratinjau...")}</div>`
		);
		frappe.call({
			method: "custom_hr.services.attendance_bulk_correction.preview_bulk_correction",
			args,
			callback(r) {
				dialog.fields_dict.preview_html.$wrapper.html(render_bulk_preview_html(r?.message || {}));
			},
		});
	}

	dialog.show();
	if (has_selected) {
		load_preview();
	}
}

function add_bulk_correction_controls(list_view) {
	if (!can_bulk_correct_attendance() || list_view._custom_hr_bulk_corr_added) return;
	list_view._custom_hr_bulk_corr_added = true;

	list_view.page.add_inner_button(__("Koreksi Massal"), () => {
		const checked = list_view.get_checked_items().map((d) => d.name);
		open_bulk_correction_dialog(list_view, checked);
	});

	list_view.page.add_action_item(__("Koreksi Kehadiran Massal"), () => {
		const checked = list_view.get_checked_items().map((d) => d.name);
		if (!checked.length) {
			frappe.msgprint(__("Pilih minimal satu dokumen Attendance terlebih dahulu."));
			return;
		}
		open_bulk_correction_dialog(list_view, checked);
	});
}

const hrms_list_settings = frappe.listview_settings["Attendance"] || {};
frappe.listview_settings["Attendance"] = {
	...hrms_list_settings,
	onload(list_view) {
		hrms_list_settings.onload?.(list_view);
		hide_employee_name_filter(list_view);
		use_date_range(list_view);
		add_bulk_correction_controls(list_view);
	},
	refresh(list_view) {
		hrms_list_settings.refresh?.(list_view);
		hide_employee_name_filter(list_view);
		use_date_range(list_view);
		add_bulk_correction_controls(list_view);
	},
};

const original_export = frappe.ui.BulkOperations.prototype.export;
frappe.ui.BulkOperations.prototype.export = function (doctype, docnames) {
	if (doctype !== "Attendance") return original_export.call(this, doctype, docnames);

	// Same steps as the original; the dialog is only reachable once the lazy bundle has loaded.
	frappe.require("data_import_tools.bundle.js", () => {
		const exporter = new frappe.data_import.DataExporter(doctype, "Insert New Records");
		exporter.dialog.set_value("export_records", "by_filter");
		exporter.filter_group.add_filters_to_filter_group([[doctype, "name", "in", docnames, false]]);

		// The dialog re-selects the mandatory fields when it finishes showing; run after that.
		exporter.dialog.$wrapper.one("shown.bs.modal", () => {
			const columns = exporter.dialog.get_field(doctype);
			columns.selected_options = ATTENDANCE_EXPORT_DEFAULTS.filter((fieldname) =>
				columns.options.some((option) => option.value === fieldname)
			);
			columns.select_options(columns.selected_options);
			columns.df.on_change?.();
		});
	});
};
