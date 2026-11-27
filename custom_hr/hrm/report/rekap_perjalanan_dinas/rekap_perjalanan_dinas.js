// Copyright (c) 2026, callmevan1120 and contributors
// For license information, please see license.txt

frappe.query_reports["Rekap Perjalanan Dinas"] = {
	filters: [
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
		},
		{
			fieldname: "to_date",
			label: __("Sampai Tanggal"),
			fieldtype: "Date",
			default: frappe.datetime.month_end(),
		},
		{
			fieldname: "employee",
			label: __("Employee"),
			fieldtype: "Link",
			options: "Employee",
		},
		{
			fieldname: "outlet",
			label: __("Outlet"),
			fieldtype: "Link",
			options: "Outlet",
		},
		{
			fieldname: "perjalanan_dinas",
			label: __("Perjalanan Dinas"),
			fieldtype: "Link",
			options: "Perjalanan Dinas",
		},
	],
};
