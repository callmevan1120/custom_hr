frappe.listview_settings["Overtime Request"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		if (doc.docstatus === 2 || doc.status === "Dibatalkan") {
			return [__("Dibatalkan"), "red", "docstatus,=,2"];
		}
		const colors = {
			"Menunggu Leader": "orange",
			"Menunggu SPV": "yellow",
			"Menunggu HRD": "blue",
			Disetujui: "green",
			Ditolak: "red",
			Dibatalkan: "red",
		};
		return [__(doc.status), colors[doc.status] || "gray", "status,=," + doc.status];
	},
};

frappe.ui.form.on("Overtime Request", {
	async setup(frm) {
		// Never cascade-cancel Attendance or Overtime List when cancelling an Overtime Request;
		// on_cancel unlinks Attendance overtime fields and removes Overtime List rows cleanly.
		frm.ignore_doctypes_on_cancel_all = ["Attendance", "Overtime List"];
		frm._allowed_outlets = await frappe
			.xcall("custom_hr.api.roster.list_outlets")
			.catch(() => []);
		// Outlets are named after their Company: a leader picks only the companies of their outlets, HR any company.
		frm.set_query("company", () => {
			if (frappe.user.has_role(["HR Manager", "HR User", "System Manager"])) return {};
			return { filters: { name: ["in", frm._allowed_outlets] } };
		});
		frm.set_query("overtime_type", () => ({
			query: "custom_hr.services.employee_scope.overtime_type_query",
			filters: { company: frm.doc.company || "" },
		}));
		frm.set_query("employee", "employees", () => {
			const filters = { status: "Active" };
			if (frm.doc.company) {
				filters.company = frm.doc.company;
			}
			return { filters };
		});
	},
	onload(frm) {
		if (frm.is_new() && !frm.doc.overtime_type) {
			frappe.db.get_value("Overtime Type", "Lembur", ["name", "disabled"], (r) => {
				if (r && !r.disabled && !frm.doc.overtime_type) {
					frm.set_value("overtime_type", "Lembur");
				}
			});
		}
	},
	refresh(frm) {
		frm.ignore_doctypes_on_cancel_all = ["Attendance", "Overtime List"];
		if (!frm.is_new()) {
			frm.set_intro(__("Approve atau tolak lembur per karyawan di Working Calendar."), "blue");
		}
	},
	start_time: update_planned_hours,
	end_time: update_planned_hours,
});

function update_planned_hours(frm) {
	const { start_time, end_time } = frm.doc;
	if (!start_time || !end_time) return;
	const [sh, sm] = start_time.split(":").map(Number);
	const [eh, em] = end_time.split(":").map(Number);
	let hours = (eh * 60 + em - (sh * 60 + sm)) / 60;
	if (hours <= 0) hours += 24;
	frm.doc.planned_hours = Math.round(hours * 100) / 100;
	frm.refresh_field("planned_hours");
}
