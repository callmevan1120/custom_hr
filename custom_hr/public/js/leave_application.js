frappe.ui.form.on("Leave Application", {
	refresh(frm) {
		frm.set_query("leave_type", () => ({
			query: "custom_hr.services.employee_scope.leave_type_query",
			filters: { employee: frm.doc.employee || "" },
		}));
	},
	before_workflow_action(frm) {
		const action = String(frm.selected_workflow_action || "").toLowerCase();
		if (action.includes("tolak") || action.includes("reject")) return;
		const attachments = frm.attachments?.get_attachments?.() || [];
		if (!attachments.length) {
			frappe.validated = false;
			frappe.throw(__("Unggah lampiran terlebih dahulu sebelum mengajukan atau menyetujui pengajuan izin."));
		}
	},
});
