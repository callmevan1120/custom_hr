frappe.listview_settings["Employee Checkin"] = {
	add_fields: ["offshift"],
	get_indicator: function (doc) {
		if (doc.offshift) {
			return [__("Off-Shift"), "yellow", "offshift,=,1"];
		}
	},
	onload: function (listview) {
		listview.page.add_inner_button(__("Attendance Gallery"), () => {
			frappe.set_route("employee-attendance-gallery");
		});

		if (
			frappe.user.has_role("HR Manager") ||
			frappe.user.has_role("HR User") ||
			frappe.user.has_role("System Manager")
		) {
			listview.page.add_inner_button(__("Proses Attendance Off-Shift"), () => {
				const dialog = new frappe.ui.Dialog({
					title: __("Proses Attendance Off-Shift"),
					fields: [
						{
							fieldname: "from_date",
							label: __("Dari Tanggal"),
							fieldtype: "Date",
							description: __("Kosongkan untuk memproses semua tanggal yang belum memiliki Attendance."),
						},
						{
							fieldname: "to_date",
							label: __("Sampai Tanggal"),
							fieldtype: "Date",
						},
						{
							fieldname: "employee",
							label: __("Employee"),
							fieldtype: "Link",
							options: "Employee",
						},
					],
					primary_action_label: __("Proses"),
					primary_action(values) {
						frappe.call({
							method: "custom_hr.services.offshift_attendance.backfill_offshift_attendances",
							args: {
								from_date: values.from_date || null,
								to_date: values.to_date || null,
								employee: values.employee || null,
							},
							freeze: true,
							freeze_message: __("Memproses Attendance off-shift..."),
							callback(r) {
								dialog.hide();
								const res = (r && r.message) || {};
								frappe.msgprint({
									title: __("Selesai"),
									indicator: res.errors ? "orange" : "green",
									message: __(
										"Diproses: {0} | Dibuat: {1} | Diperbarui: {2} | Dilewati: {3} | Gagal: {4}",
										[
											res.total || 0,
											res.created || 0,
											res.updated || 0,
											res.skipped || 0,
											res.errors || 0,
										]
									),
								});
								listview.refresh();
							},
						});
					},
				});
				dialog.show();
			});
		}

		listview.page.add_action_item(__("Fetch Shifts"), () => {
			const checkins = listview.get_checked_items().map((checkin) => checkin.name);
			frappe.call({
				method: "hrms.hr.doctype.employee_checkin.employee_checkin.bulk_fetch_shift",
				freeze: true,
				args: {
					checkins,
				},
			});
		});
	},
};
