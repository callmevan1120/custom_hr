// Copyright (c) 2026, callmevan1120 and contributors
// For license information, please see license.txt

frappe.ui.form.on("Travel Request", {
	setup(frm) {
		frm.ignore_doctypes_on_cancel_all = ["Attendance", "Employee Checkin"];
		frm.set_query("employee", "additional_employees", () => {
			const filters = { status: "Active" };
			if (frm.doc.company) {
				filters.company = frm.doc.company;
			}
			if (frm.doc.employee) {
				filters.name = ["!=", frm.doc.employee];
			}
			return { filters };
		});
	},

	refresh(frm) {
		frm.ignore_doctypes_on_cancel_all = ["Attendance", "Employee Checkin"];
		update_travel_total_days(frm);
	},

	from_date(frm) {
		update_travel_total_days(frm);
	},

	to_date(frm) {
		update_travel_total_days(frm);
	},
});

function update_travel_total_days(frm) {
	if (!frm.doc.from_date || !frm.doc.to_date) {
		return;
	}
	const diff = frappe.datetime.get_day_diff(frm.doc.to_date, frm.doc.from_date);
	if (diff >= 0) {
		frm.set_value("total_days", diff + 1);
	}
}
