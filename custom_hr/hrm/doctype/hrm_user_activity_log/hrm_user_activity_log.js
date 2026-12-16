// Copyright (c) 2026, callmevan1120 and contributors
// For license information, please see license.txt

frappe.ui.form.on("HRM User Activity Log", {
	refresh(frm) {
		if (frm.is_new()) return;

		frm.disable_save();

		const plain = frm.doc.__onload?.plain_explanation || null;
		render_plain_explanation(frm, plain);

		const dateStr = frm.doc.event_time ? String(frm.doc.event_time).slice(0, 10) : "";

		frm.add_custom_button(__("Buka di Monitor"), () => {
			frappe.route_options = {
				user: frm.doc.user || "",
				employee: frm.doc.employee || "",
				from_date: dateStr || "",
				to_date: dateStr || "",
			};
			frappe.set_route("user-activity-monitor");
		});

		if (frm.doc.client_session_id) {
			frm.add_custom_button(__("Lihat Log Sesi Ini"), () => {
				frappe.set_route("List", "HRM User Activity Log", {
					client_session_id: frm.doc.client_session_id,
				});
			});
		}

		frm.add_custom_button(__("Copy Ringkasan"), () => {
			const lines = [
				plain?.what ? `Kejadian: ${plain.what}` : "",
				plain?.when_doing ? `Saat: ${plain.when_doing}` : "",
				plain?.problem ? `Penyebab: ${plain.problem}` : "",
				plain?.hint ? `Saran: ${plain.hint}` : "",
				`Log: ${frm.doc.name}`,
				`Waktu: ${frm.doc.event_time || "-"}`,
				`User: ${frm.doc.user || "-"} | Employee: ${frm.doc.employee || "-"} ${frm.doc.employee_name || ""}`.trim(),
				`Level: ${frm.doc.level || "-"} | Source: ${frm.doc.source || "-"} | Category: ${frm.doc.category || "-"}`,
				`Action: ${frm.doc.action || "-"} (${frm.doc.http_method || ""} ${frm.doc.http_status || ""})`,
				`Endpoint: ${frm.doc.request_path || "-"} | Route: ${frm.doc.client_route || "-"}`,
				`Device: ${frm.doc.device_info || "-"} | IP: ${frm.doc.ip_address || "-"}`,
				`Session/Trace/Req: ${frm.doc.client_session_id || "-"} / ${frm.doc.trace_id || "-"} / ${frm.doc.request_id || "-"}`,
				`Summary: ${frm.doc.summary || "-"}`,
				frm.doc.error_message ? `Error (${frm.doc.error_type || "-"}): ${frm.doc.error_message}` : "",
				frm.doc.response_preview ? `Response Preview: ${frm.doc.response_preview}` : "",
				frm.doc.breadcrumbs ? `Breadcrumbs:\n${frm.doc.breadcrumbs}` : "",
			].filter(Boolean);
			frappe.utils.copy_to_clipboard(lines.join("\n"), __("Ringkasan diagnostik disalin"));
		});

		if (frm.doc.integrity_hash) {
			frappe.call({
				method: "custom_hr.hrm.doctype.hrm_user_activity_log.hrm_user_activity_log.check_integrity",
				args: { name: frm.doc.name },
				callback(r) {
					const verified = r?.message?.verified;
					if (verified === true) {
						frm.set_intro(__("Integritas SHA-256 terverifikasi (log tidak pernah dimodifikasi)."), "green");
					} else if (verified === false) {
						frm.set_intro(__("Peringatan: Hash integritas SHA-256 tidak cocok dengan isi log."), "red");
					}
				},
			});
		}
	},
});

function render_plain_explanation(frm, plain) {
	const $container = frm.$wrapper.find(".form-layout");
	$container.find(".hrm-plain-log-box").remove();
	if (!plain || !plain.what) return;

	const esc = frappe.utils.escape_html;
	const level = frm.doc.level || "Info";
	const styles = {
		Error: "background:rgba(220,38,38,0.06);border:1px solid rgba(220,38,38,0.25);",
		Warning: "background:rgba(217,119,6,0.08);border:1px solid rgba(217,119,6,0.25);",
		Info: "background:rgba(22,163,74,0.06);border:1px solid rgba(22,163,74,0.22);",
	};
	const html = `
		<div class="hrm-plain-log-box" style="${styles[level] || styles.Info}border-radius:8px;padding:12px 14px;margin:0 15px 14px;font-size:13px;line-height:1.5;">
			<div style="font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:0.03em;color:var(--text-muted);margin-bottom:4px;">
				${__("Ringkasan Bahasa Awam")} · ${esc(plain.level_label || level)} · ${esc(plain.category_label || frm.doc.category || "")}
			</div>
			<div style="font-size:14.5px;font-weight:700;margin-bottom:6px;">${esc(plain.what)}</div>
			<div><strong>${__("Kapan terjadi")}:</strong> ${esc(plain.when_at || frm.doc.event_time || "-")}</div>
			${plain.when_doing ? `<div style="margin-top:4px;"><strong>${__("Pada saat aktivitas")}:</strong> ${esc(plain.when_doing)}</div>` : ""}
			${plain.problem ? `<div style="margin-top:4px;"><strong>${__("Penyebab / Detail masalah")}:</strong> ${esc(plain.problem)}</div>` : ""}
			${plain.hint ? `<div style="margin-top:6px;padding-top:6px;border-top:1px dashed var(--border-color);"><strong>${__("Saran tindak lanjut")}:</strong> ${esc(plain.hint)}</div>` : ""}
		</div>
	`;
	$container.prepend(html);
}
