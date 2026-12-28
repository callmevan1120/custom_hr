function parse_local_ymd(ymd) {
	if (!ymd) return null;
	const parts = String(ymd).split("-").map(Number);
	if (parts.length !== 3 || parts.some(Number.isNaN)) return null;
	return new Date(parts[0], parts[1] - 1, parts[2]);
}

function set_desk_picker_min(frm, fieldname, min_ymd) {
	const ctrl = frm.fields_dict?.[fieldname];
	if (!ctrl) return;
	const min_obj = parse_local_ymd(min_ymd);
	ctrl.df.min_date = min_obj || undefined;
	if (ctrl.datepicker) {
		ctrl.datepicker.update("minDate", min_obj || false);
	}
}

function apply_desk_leave_date_policy(frm, clear_invalid = false) {
	const info = frm._leave_date_policies;
	if (!info || frm.doc.docstatus !== 0 || info.can_bypass_in_desk) {
		set_desk_picker_min(frm, "from_date", null);
		set_desk_picker_min(frm, "to_date", null);
		return;
	}
	const policy = frm.doc.leave_type ? info.policies?.[frm.doc.leave_type] : null;
	const min_ymd = policy?.min_date || null;
	set_desk_picker_min(frm, "from_date", min_ymd);

	if (clear_invalid && min_ymd && frm.doc.from_date && frm.doc.from_date < min_ymd) {
		frm.set_value("from_date", "");
		if (frm.doc.to_date && frm.doc.to_date < min_ymd) {
			frm.set_value("to_date", "");
		}
		const msg =
			policy.min_hari_sebelum > 0
				? __("Pengajuan {0} minimal {1} hari sebelumnya (paling cepat {2}).", [
						frm.doc.leave_type,
						policy.min_hari_sebelum,
						frappe.datetime.str_to_user(min_ymd),
				  ])
				: __("Pengajuan {0} tidak diperbolehkan backdate. Pilih tanggal {1} atau setelahnya.", [
						frm.doc.leave_type,
						frappe.datetime.str_to_user(min_ymd),
				  ]);
		frappe.show_alert({ message: msg, indicator: "orange" });
	}

	const to_min =
		frm.doc.from_date && (!min_ymd || frm.doc.from_date >= min_ymd) ? frm.doc.from_date : min_ymd;
	set_desk_picker_min(frm, "to_date", to_min);
}

frappe.ui.form.on("Leave Application", {
	refresh(frm) {
		frm.set_query("leave_type", () => ({
			query: "custom_hr.services.employee_scope.leave_type_query",
			filters: { employee: frm.doc.employee || "" },
		}));
		if (frm.doc.docstatus === 0) {
			frappe.call({
				method: "custom_hr.services.leave_date_policy.get_leave_type_date_policies",
				type: "GET",
				callback(r) {
					if (r.message) {
						frm._leave_date_policies = r.message;
						apply_desk_leave_date_policy(frm, false);
					}
				},
			});
		}
		if (!frm.is_new() && frm.doc.docstatus === 0 && (frm.doc.leave_workflow_state || "Open") === "Open") {
			const attachments = frm.attachments?.get_attachments?.() || [];
			if (!attachments.length) {
				frm.set_intro(__("Unggah minimal satu lampiran di panel kiri, lalu klik tombol Actions → Ajukan agar pengajuan masuk ke atasan/HRD."), "orange");
			}
		}
	},
	leave_type(frm) {
		apply_desk_leave_date_policy(frm, true);
	},
	from_date(frm) {
		apply_desk_leave_date_policy(frm, true);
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
