frappe.listview_settings["BPJS Payment Proof"] = {
	add_fields: ["review_status", "ocr_status", "auto_approved"],
	get_indicator(doc) {
		if (doc.review_status === "Disetujui") {
			return [
				doc.auto_approved ? __("Disetujui (Auto)") : __("Disetujui"),
				"green",
				"review_status,=,Disetujui",
			];
		}
		if (doc.review_status === "Ditolak") {
			return [__("Ditolak"), "red", "review_status,=,Ditolak"];
		}
		if (doc.ocr_status === "Menunggu") {
			return [__("Sedang Diverifikasi"), "blue", "ocr_status,=,Menunggu"];
		}
		return [__("Perlu Cek"), "orange", "review_status,=,Perlu Cek"];
	},
	onload(listview) {
		listview.page.add_inner_button(__("BPJS Gallery"), () => {
			frappe.set_route("bpjs-proof-gallery");
		});
		listview.page.add_action_item(__("Setujui Terpilih"), async () => {
			const names = listview.get_checked_items(true);
			if (!names.length) {
				frappe.msgprint(__("Pilih minimal satu dokumen terlebih dahulu."));
				return;
			}
			const { message } = await frappe.call({
				method: "custom_hr.api.bpjs_proof.bulk_approve_bpjs_proofs",
				type: "POST",
				args: { names },
				freeze: true,
			});
			frappe.show_alert({
				message: __("{0} bukti bayar BPJS disetujui.", [message.approved]),
				indicator: "green",
			});
			listview.refresh();
		});
	},
};
