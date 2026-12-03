const hrms_payroll_entry_list = frappe.listview_settings["Payroll Entry"] || {};

frappe.listview_settings["Payroll Entry"] = {
	...hrms_payroll_entry_list,
	onload(list_view) {
		hrms_payroll_entry_list.onload?.(list_view);
		if (frappe.model.can_read("Payroll Entry")) {
			list_view.page.add_inner_button(__("Preflight"), () => open_payroll_preflight());
		}
		if (frappe.model.can_submit("Payroll Entry")) {
			list_view.page.add_inner_button(__("Bulk Create Payroll Entry"), () => open_bulk_payroll("create", list_view));
		}
		if (frappe.model.can_write("Payroll Entry") && frappe.model.can_submit("Additional Salary")) {
			list_view.page.add_inner_button(__("Cocokkan dengan Excel"), () => open_payroll_match());
		}
		if (frappe.model.can_create("Journal Entry") && frappe.model.can_read("Payroll Entry")) {
			list_view.page.add_inner_button(__("Buat Jurnal Intercompany"), () => open_payroll_intercompany(null, list_view));
		}
	},
};
