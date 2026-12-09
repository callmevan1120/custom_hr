// Copyright (c) 2026, callmevan1120 and contributors
// For license information, please see license.txt

frappe.query_reports["Laporan Attendance"] = {
	filters: [
		{
			fieldname: "view_mode",
			label: __("Tampilan"),
			fieldtype: "Select",
			options: "Rekap per Karyawan\nDetail Harian",
			default: "Rekap per Karyawan",
			reqd: 1,
		},
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
			default: frappe.defaults.get_user_default("Company"),
		},
		{
			fieldname: "from_date",
			label: __("Dari Tanggal"),
			fieldtype: "Date",
			default: frappe.datetime.month_start(),
			reqd: 1,
		},
		{
			fieldname: "to_date",
			label: __("Sampai Tanggal"),
			fieldtype: "Date",
			default: frappe.datetime.month_end(),
			reqd: 1,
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
			fieldname: "status",
			label: __("Status"),
			fieldtype: "Select",
			options: "\nPresent\nAbsent\nOn Leave\nHalf Day\nPerjalanan Dinas",
		},
		{
			fieldname: "grooming_status",
			label: __("Review Grooming"),
			fieldtype: "Select",
			options: "\nSesuai\nTidak Sesuai\nMenunggu\nBelum Grooming",
		},
	],

	formatter: function (value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (!data) {
			return value;
		}

		if (column.fieldname === "status" && data.status) {
			const colors = {
				Present: "green",
				Absent: "red",
				"On Leave": "orange",
				"Half Day": "yellow",
			};
			const color = colors[data.status] || "gray";
			return `<span class="indicator-pill ${color}">${frappe.utils.escape_html(__(data.status))}</span>`;
		}

		if (
			(column.fieldname === "grooming_status" || column.fieldname === "nail_review_status") &&
			data[column.fieldname]
		) {
			const gColors = {
				Sesuai: "green",
				"Tidak Sesuai": "red",
				Menunggu: "orange",
			};
			const gVal = data[column.fieldname];
			const gColor = gColors[gVal] || "gray";
			return `<span class="indicator-pill ${gColor}">${frappe.utils.escape_html(__(gVal))}</span>`;
		}

		if (
			(column.fieldname === "absent" ||
				column.fieldname === "grooming_tidak_sesuai" ||
				column.fieldname === "nail_tidak_sesuai") &&
			cint(data[column.fieldname]) > 0
		) {
			return `<span style="color: var(--red-600); font-weight: 600;">${value}</span>`;
		}

		if (column.fieldname === "business_trip" && cint(data.business_trip) > 0) {
			return `<span style="color: var(--blue-600); font-weight: 600;">${value}</span>`;
		}

		if (column.fieldname === "attendance_rate" && data.attendance_rate != null) {
			const rate = flt(data.attendance_rate);
			const color =
				rate >= 90 ? "var(--green-600)" : rate >= 75 ? "var(--orange-600)" : "var(--red-600)";
			return `<span style="color: ${color}; font-weight: 600;">${value}</span>`;
		}

		return value;
	},
};
