(function () {
	const PAYROLL_FORM_DOCTYPES = [
		"Payroll Entry",
		"Salary Slip",
		"Salary Structure",
		"Salary Structure Assignment",
		"Additional Salary",
		"Bulk Salary Structure Assignment",
	];

	function get_scope_info() {
		if (!frappe._payroll_scope_promise) {
			frappe._payroll_scope_promise = frappe
				.call({
					method: "custom_hr.services.payroll_access.get_my_payroll_scope",
					type: "GET",
				})
				.then((r) => r.message || { scope: "all", default_company_allowed: true })
				.catch(() => ({ scope: "all", default_company_allowed: true }));
		}
		return frappe._payroll_scope_promise;
	}

	function apply_queries(frm) {
		if (frm.fields_dict.company) {
			frm.set_query("company", () => ({
				query: "custom_hr.services.payroll_access.payroll_company_query",
			}));
		}
		if (frm.fields_dict.employee) {
			frm.set_query("employee", () => {
				const filters = {};
				if (frm.doc.company) filters.company = frm.doc.company;
				return {
					query: "custom_hr.services.payroll_access.payroll_employee_query",
					filters,
				};
			});
		}
	}

	function apply_defaults(frm) {
		get_scope_info().then((info) => {
			if (!info || (info.scope !== "ph" && info.scope !== "outlet")) return;

			const is_fresh = frm.is_new() || frm.doctype === "Bulk Salary Structure Assignment";
			if (is_fresh && frm.fields_dict.company && frm.doc.company && !info.default_company_allowed) {
				const global_default = frappe.defaults.get_user_default("Company") || frappe.sys_defaults?.company;
				if (frm.doc.company === global_default) {
					frm.set_value("company", "");
					if (frm.fields_dict.payroll_payable_account) frm.set_value("payroll_payable_account", "");
					if (frm.fields_dict.cost_center) frm.set_value("cost_center", "");
				}
			}

			if (frm.doctype === "Salary Structure" && frm.fields_dict.berlaku_untuk) {
				const allowed_opt = info.scope === "outlet" ? "Khusus Outlet" : "Khusus Non-Outlet";
				frm.set_df_property("berlaku_untuk", "options", allowed_opt);
				if (frm.is_new() && frm.doc.berlaku_untuk !== allowed_opt) {
					frm.set_value("berlaku_untuk", allowed_opt);
				}
			}
		});
	}

	for (const dt of PAYROLL_FORM_DOCTYPES) {
		frappe.ui.form.on(dt, {
			setup(frm) {
				apply_queries(frm);
			},
			refresh(frm) {
				apply_queries(frm);
				apply_defaults(frm);
			},
		});
	}
})();
