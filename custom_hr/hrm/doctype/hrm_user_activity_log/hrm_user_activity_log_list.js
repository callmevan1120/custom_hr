// Copyright (c) 2026, callmevan1120 and contributors
// For license information, please see license.txt

frappe.listview_settings["HRM User Activity Log"] = {
	add_fields: ["level", "http_status", "source", "category", "device_info", "request_path"],
	get_indicator(doc) {
		if (doc.level === "Error") {
			return [__("Masalah (Error)"), "red", "level,=,Error"];
		}
		if (doc.level === "Warning") {
			return [__("Peringatan"), "orange", "level,=,Warning"];
		}
		return [__("Berhasil / Info"), "green", "level,=,Info"];
	},
	onload(listview) {
		listview.page.add_inner_button(__("User Activity Monitor"), () => {
			frappe.set_route("user-activity-monitor");
		});
	},
};
