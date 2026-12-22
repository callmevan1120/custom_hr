// Side-by-side preview of both BPJS payment receipts + quick HRD review & OCR recheck buttons.

function formatRupiah(val) {
	const num = Number(val || 0);
	if (!num) return "-";
	return "Rp " + Math.round(num).toLocaleString("id-ID");
}

function receiptCardHtml({ title, imageUrl, matched, expected, detected, detectedName, nameScore, summary }) {
	const esc = frappe.utils.escape_html;
	const badgeClass = matched ? "indicator-pill green" : "indicator-pill orange";
	const badgeText = matched ? __("Cocok") : __("Perlu Cek");
	const imgBlock =
		imageUrl && imageUrl !== "pending"
			? `<a href="${esc(imageUrl)}" target="_blank" rel="noopener" style="display:block;margin-bottom:10px">
				<img src="${esc(imageUrl)}" alt="${esc(title)}" style="width:100%;max-height:360px;object-fit:contain;background:#f8f9fa;border-radius:6px;border:1px solid var(--border-color)">
			</a>`
			: `<div class="text-muted small" style="padding:24px;text-align:center;border:1px dashed var(--border-color);border-radius:6px;margin-bottom:10px">${__("Belum ada gambar")}</div>`;

	return `<div style="flex:1 1 280px;border:1px solid var(--border-color);border-radius:8px;padding:12px;background:var(--card-bg)">
		<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px">
			<strong>${esc(title)}</strong>
			<span class="${badgeClass}">${badgeText}</span>
		</div>
		${imgBlock}
		<div class="small" style="display:grid;gap:4px">
			<div><span class="text-muted">${__("Nominal Acuan")}:</span> <strong>${esc(formatRupiah(expected))}</strong></div>
			<div><span class="text-muted">${__("Nominal Terbaca")}:</span> <strong>${esc(formatRupiah(detected))}</strong></div>
			<div><span class="text-muted">${__("Nama Terbaca")}:</span> ${esc(detectedName || "-")} (${Number(nameScore || 0).toFixed(0)}%)</div>
			<div class="text-muted" style="margin-top:4px">${esc(summary || "-")}</div>
		</div>
	</div>`;
}

frappe.ui.form.on("BPJS Payment Proof", {
	refresh(frm) {
		const doc = frm.doc;
		const esc = frappe.utils.escape_html;
		const dupBanner = doc.duplicate_warning
			? `<div class="alert alert-danger" style="margin-bottom:12px"><strong>${__("Peringatan Duplikat")}:</strong> ${esc(doc.duplicate_warning)}</div>`
			: "";

		const html = `${dupBanner}<div style="display:flex;flex-wrap:wrap;gap:12px">
			${receiptCardHtml({
				title: __("BPJS Kesehatan"),
				imageUrl: doc.kesehatan_image,
				matched: !!doc.kesehatan_matched,
				expected: doc.kesehatan_expected_amount,
				detected: doc.kesehatan_detected_amount,
				detectedName: doc.kesehatan_detected_name,
				nameScore: doc.kesehatan_name_score,
				summary: doc.kesehatan_summary,
			})}
			${receiptCardHtml({
				title: __("BPJS Ketenagakerjaan"),
				imageUrl: doc.kt_image,
				matched: !!doc.kt_matched,
				expected: doc.kt_expected_amount,
				detected: doc.kt_detected_amount,
				detectedName: doc.kt_detected_name,
				nameScore: doc.kt_name_score,
				summary: doc.kt_summary,
			})}
		</div>`;

		frm.get_field("proof_preview_html").$wrapper.html(html);

		if (frm.is_new()) return;

		if (doc.review_status !== "Disetujui") {
			frm.add_custom_button(__("Setujui"), async () => {
				await frappe.call({
					method: "custom_hr.api.bpjs_proof.review_bpjs_proof",
					type: "POST",
					args: { name: doc.name, status: "Disetujui", note: doc.review_note || "" },
					freeze: true,
				});
				frappe.show_alert({ message: __("Bukti bayar BPJS disetujui."), indicator: "green" });
				frm.reload_doc();
			}).addClass("btn-primary");
		}

		if (doc.review_status !== "Ditolak") {
			frm.add_custom_button(__("Tolak"), () => {
				frappe.prompt(
					{
						fieldname: "note",
						fieldtype: "Small Text",
						label: __("Alasan Penolakan"),
						reqd: 1,
						default: doc.review_note || "",
					},
					async (values) => {
						await frappe.call({
							method: "custom_hr.api.bpjs_proof.review_bpjs_proof",
							type: "POST",
							args: { name: doc.name, status: "Ditolak", note: values.note },
							freeze: true,
						});
						frappe.show_alert({ message: __("Bukti bayar BPJS ditolak."), indicator: "red" });
						frm.reload_doc();
					},
					__("Tolak Bukti Bayar BPJS"),
					__("Tolak")
				);
			});
		}

		frm.add_custom_button(__("Baca Ulang OCR"), async () => {
			const { message } = await frappe.call({
				method: "custom_hr.api.bpjs_proof.recheck_bpjs_proof",
				type: "POST",
				args: { name: doc.name },
				freeze: true,
				freeze_message: __("Membaca gambar bukti bayar dengan OCR..."),
			});
			frappe.show_alert({
				message: `${__("Hasil OCR")}: ${__(message.ocr_status)} (${__(message.review_status)})`,
				indicator: message.review_status === "Disetujui" ? "green" : "orange",
			});
			frm.reload_doc();
		});
	},
});
