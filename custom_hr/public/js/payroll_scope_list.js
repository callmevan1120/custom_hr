(function () {
	const PAYROLL_LIST_DOCTYPES = [
		"Payroll Entry",
		"Salary Slip",
		"Salary Structure",
		"Salary Structure Assignment",
		"Additional Salary",
	];

	function scope_list_filters(list_view) {
		const fields = list_view?.page?.fields_dict || {};
		if (fields.company) {
			fields.company.get_query = () => ({
				query: "custom_hr.services.payroll_access.payroll_company_query",
			});
		}
		if (fields.employee) {
			fields.employee.get_query = () => ({
				query: "custom_hr.services.payroll_access.payroll_employee_query",
			});
		}
	}

	for (const dt of PAYROLL_LIST_DOCTYPES) {
		const prev = frappe.listview_settings[dt] || {};
		if (prev._payroll_scope_wrapped) continue;
		const prev_onload = prev.onload;
		frappe.listview_settings[dt] = {
			...prev,
			_payroll_scope_wrapped: true,
			onload(list_view) {
				prev_onload?.(list_view);
				scope_list_filters(list_view);
			},
		};
	}
})();
