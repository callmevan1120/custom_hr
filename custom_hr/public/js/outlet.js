frappe.listview_settings["Outlet"] = {
	onload(listview) {
		listview.page.add_inner_button(__("Sinkron dari Company"), () => {
			frappe.confirm(
				__(
					"Buat data Outlet untuk semua leaf Company di luar JURI GROUP, PT. JUARA ROTI INDONESIA, OUTLET, TRAINING, dan OUTLET PAMERAN?"
				),
				() => {
					frappe.call({
						method: "custom_hr.api.outlet.sync_outlets_from_companies",
						freeze: true,
						callback: (r) => {
							if (!r.exc) {
								frappe.show_alert({
									message: __("Outlet baru dibuat: {0}", [r.message.created]),
									indicator: "green",
								});
								listview.refresh();
							}
						},
					});
				}
			);
		});
	},
};

frappe.ui.form.on("Outlet", {
	// one shift mode at a time: ticking one clears the other
	enable_outlet_auto_shift(frm) {
		if (frm.doc.enable_outlet_auto_shift && frm.doc.manual_shift_choice) frm.set_value("manual_shift_choice", 0);
	},
	manual_shift_choice(frm) {
		if (frm.doc.manual_shift_choice && frm.doc.enable_outlet_auto_shift) frm.set_value("enable_outlet_auto_shift", 0);
	},
	async shift_location(frm) {
		const location = frm.doc.shift_location;
		if (!location) return;
		const result = await frappe.db.get_value("Shift Location", location, "checkin_radius");
		if (frm.doc.shift_location === location && result.message) {
			await frm.set_value("checkin_radius", result.message.checkin_radius);
		}
	},
	refresh(frm) {
		// Frappe hides `autoname: field:company` on saved docs; keep it visible (read-only after creation).
		frm.toggle_display("company", true);
		frm.set_df_property("company", "read_only", frm.is_new() ? 0 : 1);
		frm.set_intro(
			__(
				"Jeda Peralihan IN bukan toleransi terlambat; toleransi tetap diatur pada Shift Type."
			),
			"blue"
		);
		if (frm.is_new()) return;
		frm.add_custom_button(__("Provision Karyawan"), () => {
			frappe.call({
				method: "custom_hr.api.outlet.provision_outlet",
				args: { outlet: frm.doc.name },
				freeze: true,
				callback: (r) => {
					if (!r.exc) {
						frappe.msgprint(
							__("Karyawan diproses: {0}, libur di-assign: {1}", [
								r.message.employees,
								r.message.holidays_assigned,
							])
						);
					}
				},
			});
		});
	},
});
