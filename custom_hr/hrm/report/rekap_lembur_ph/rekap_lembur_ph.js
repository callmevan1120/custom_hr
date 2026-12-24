// Copyright (c) 2026, callmevan1120 and contributors
// For license information, please see license.txt

function default_ph_cutoff_range() {
	const today = frappe.datetime.str_to_obj(frappe.datetime.get_today());
	const y = today.getFullYear();
	const m = today.getMonth();
	const start = today.getDate() >= 26 ? new Date(y, m, 26) : new Date(y, m - 1, 26);
	const end = today.getDate() >= 26 ? new Date(y, m + 1, 25) : new Date(y, m, 25);
	return {
		from_date: frappe.datetime.obj_to_str(start),
		to_date: frappe.datetime.obj_to_str(end),
	};
}

function format_ph_hours(val) {
	if (val == null || val === "" || flt(val) === 0) {
		return "";
	}
	return String(flt(val, 2));
}

const ph_cutoff = default_ph_cutoff_range();

frappe.query_reports["Rekap Lembur PH"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("Dari Tanggal"),
			fieldtype: "Date",
			default: ph_cutoff.from_date,
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: __("Sampai Tanggal"),
			fieldtype: "Date",
			default: ph_cutoff.to_date,
			reqd: 1,
		},
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			get_query: () => ({ query: "custom_hr.services.payroll_access.payroll_company_query" }),
		},
		{
			fieldname: "department",
			label: __("Department"),
			fieldtype: "Link",
			options: "Department",
		},
		{
			fieldname: "employee",
			label: __("Karyawan"),
			fieldtype: "Link",
			options: "Employee",
			get_query: () => ({ filters: { outlet: ["is", "not set"] } }),
		},
		{
			fieldname: "sumber_jam",
			label: __("Sumber Jam"),
			fieldtype: "Select",
			options: "Dibayar (Disetujui & Aktual)\nDisetujui (Jam Rencana)\nAktual Attendance",
			default: "Dibayar (Disetujui & Aktual)",
		},
		{
			fieldname: "tampilkan_tanpa_lembur",
			label: __("Tampilkan Karyawan 0 Jam"),
			fieldtype: "Check",
			default: 0,
		},
	],

	onload: function (report) {
		report.page.add_inner_button(__("Export Excel (Format Sheet)"), () => {
			const filters = report.get_filter_values(true);
			if (!filters) return;
			const qs = new URLSearchParams({ kelompok: "PH (Non-Outlet)" });
			Object.entries(filters).forEach(([k, v]) => {
				if (v !== undefined && v !== null && v !== "") {
					qs.set(k, v);
				}
			});
			window.open(
				"/api/method/custom_hr.services.rekap_lembur.export_rekap_lembur_excel?" + qs.toString(),
				"_blank"
			);
		});
	},

	after_datatable_render: function (datatable) {
		if (!datatable || !datatable.header || !Array.isArray(datatable.datamanager?.columns)) {
			return;
		}
		datatable.datamanager.columns.forEach((col, idx) => {
			if (col.fieldname !== "total_hours") return;
			const cell = datatable.header.querySelector(`.dt-cell--col-${idx}`);
			if (cell) {
				cell.style.backgroundColor = "#ff9900";
				cell.style.color = "#0f172a";
			}
		});
	},

	formatter: function (value, row, column, data, default_formatter) {
		if (!data) {
			return default_formatter(value, row, column, data);
		}
		const isTotal = Boolean(data.is_total_row);

		if (column.is_date_col) {
			const text = format_ph_hours(data[column.fieldname]);
			if (!text) return "";
			const weight = isTotal ? "700" : "500";
			return `<span style="display:block;text-align:center;font-weight:${weight};">${frappe.utils.escape_html(text)}</span>`;
		}

		if (column.fieldname === "employee_name" && !isTotal && data.employee) {
			const safeName = frappe.utils.escape_html(data.employee_name || data.employee);
			return `<a href="/app/employee/${encodeURIComponent(data.employee)}">${safeName}</a>`;
		}

		if (column.fieldname === "total_hours") {
			const text = format_ph_hours(data.total_hours) || "0";
			const bg = isTotal ? "#ff9900" : "#fff2cc";
			return `<span style="display:block;text-align:right;background:${bg};font-weight:700;padding:0 4px;border-radius:2px;">${frappe.utils.escape_html(text)}</span>`;
		}

		if (column.fieldname === "reguler_hours" || column.fieldname === "holiday_hours") {
			const text = format_ph_hours(data[column.fieldname]) || "0";
			const weight = isTotal ? "700" : "500";
			return `<span style="font-weight:${weight};">${frappe.utils.escape_html(text)}</span>`;
		}

		const formatted = default_formatter(value, row, column, data);
		return isTotal ? `<b>${formatted}</b>` : formatted;
	},
};
