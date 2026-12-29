# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Employee upload & HRD review API for monthly BPJS payment proofs (Kesehatan + Ketenagakerjaan)."""

from __future__ import annotations

import hashlib
import json
import re

import frappe
from frappe import _
from frappe.utils import cint, getdate, now_datetime, nowdate
from custom_hr.services.employee_outlet import get_current_employee
from custom_hr.services.bpjs_proof_ocr import (
	combine_verdict,
	evaluate_receipt,
	get_bpjs_proof_targets,
	get_bpjs_proof_window,
	is_bpjs_upload_window_open,
	validate_proof_image,
)

DOCTYPE = "BPJS Payment Proof"
HR_ROLES = frozenset({"HR Manager", "HR User", "System Manager"})
PERIOD_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
REVIEW_STATUSES = ("Perlu Cek", "Disetujui", "Ditolak")
HISTORY_LIMIT = 12


def _require_outlet_employee(employee: str) -> dict:
	row = frappe.db.get_value("Employee", employee, ["employee_name", "outlet"], as_dict=True)
	if not row or not row.get("outlet"):
		frappe.throw(_("Fitur Bukti Bayar BPJS hanya tersedia untuk kru outlet."), frappe.PermissionError)
	return row


def _require_hr() -> None:
	user = frappe.session.user
	if user == "Administrator":
		return
	if not user or user == "Guest" or not (set(frappe.get_roles(user)) & HR_ROLES):
		frappe.throw(_("Hanya HR User / HR Manager / System Manager yang dapat melakukan aksi ini."), frappe.PermissionError)


def _current_period() -> str:
	return str(nowdate())[:7]


def _normalize_period(period_month: str | None) -> str:
	current = _current_period()
	if not period_month:
		return current
	period = period_month.strip()
	if not PERIOD_RE.match(period):
		frappe.throw(_("Periode bulan tidak valid. Gunakan format YYYY-MM."))
	if period != current:
		frappe.throw(_("Bukti bayar BPJS hanya dapat diunggah untuk periode bulan berjalan ({0}).").format(current))
	return period


def _save_private_proof(content: bytes, ext: str, attached_to_name: str, filename_prefix: str) -> str:
	file_doc = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"{filename_prefix}.{ext}",
			"attached_to_doctype": DOCTYPE,
			"attached_to_name": attached_to_name,
			"is_private": 1,
			"content": content,
		}
	)
	file_doc.flags.ignore_permissions = True
	file_doc.insert()
	return file_doc.file_url


def _read_attached_bytes(file_url: str) -> bytes:
	if not file_url:
		frappe.throw(_("File gambar bukti bayar tidak ditemukan."))
	file_name = frappe.db.get_value("File", {"file_url": file_url}, "name")
	if not file_name:
		frappe.throw(_("Lampiran {0} tidak ditemukan di penyimpanan.").format(file_url))
	file_doc = frappe.get_doc("File", file_name)
	content = file_doc.get_content()
	return content.encode("utf-8") if isinstance(content, str) else content


def _find_duplicate_warning(current_name: str | None, kesehatan_hash: str, kt_hash: str) -> str:
	warnings = []
	for label, digest in (("BPJS Kesehatan", kesehatan_hash), ("BPJS Ketenagakerjaan", kt_hash)):
		if not digest:
			continue
		filters = {"name": ["!=", current_name]} if current_name else {}
		matches = frappe.get_all(
			DOCTYPE,
			filters=filters,
			or_filters={"kesehatan_hash": digest, "kt_hash": digest},
			fields=["name", "employee_name", "period_month"],
			limit=1,
			ignore_permissions=True,
		)
		if matches:
			hit = matches[0]
			warnings.append(
				f"Gambar {label} identik dengan bukti {hit.name} ({hit.employee_name}, periode {hit.period_month})."
			)
	return " ".join(warnings)


def _reset_pending_ocr_fields(doc, kesehatan_hash: str, kt_hash: str) -> None:
	"""Prepare a newly submitted or re-uploaded proof for background OCR without stale results."""
	targets = get_bpjs_proof_targets()
	live_name = frappe.db.get_value("Employee", doc.employee, "employee_name") if doc.employee else None
	if live_name and doc.employee_name != live_name:
		doc.employee_name = live_name

	doc.kesehatan_expected_amount = targets["kesehatan"]
	doc.kesehatan_detected_amount = 0
	doc.kesehatan_detected_name = ""
	doc.kesehatan_name_score = 0
	doc.kesehatan_matched = 0
	doc.kesehatan_summary = ""
	doc.kesehatan_ocr_text = ""
	doc.kesehatan_hash = kesehatan_hash

	doc.kt_expected_amount = targets["kt"]
	doc.kt_detected_amount = 0
	doc.kt_detected_name = ""
	doc.kt_name_score = 0
	doc.kt_matched = 0
	doc.kt_summary = ""
	doc.kt_ocr_text = ""
	doc.kt_hash = kt_hash

	doc.ocr_status = "Menunggu"
	doc.duplicate_warning = ""
	doc.match_summary = _("Sedang diverifikasi otomatis oleh OCR...")
	doc.review_status = "Perlu Cek"
	doc.auto_approved = 0
	doc.reviewed_by = None
	doc.reviewed_on = None


def _is_ocr_job_stale_or_reviewed(
	doc,
	expected_kes_hash: str | None = None,
	expected_kt_hash: str | None = None,
) -> bool:
	"""True when HR already reviewed manually or a newer employee re-upload superseded this job."""
	if doc.review_status in ("Disetujui", "Ditolak") and doc.reviewed_by:
		return True
	if expected_kes_hash and doc.kesehatan_hash != expected_kes_hash:
		return True
	if expected_kt_hash and doc.kt_hash != expected_kt_hash:
		return True
	return False


def _compute_ocr_evaluation(
	doc_name: str,
	employee: str | None,
	fallback_employee_name: str | None,
	kesehatan_bytes: bytes,
	kt_bytes: bytes,
	kesehatan_hash: str,
	kt_hash: str,
	*,
	ocr_fn=None,
) -> dict:
	targets = get_bpjs_proof_targets()
	live_name = frappe.db.get_value("Employee", employee, "employee_name") if employee else None
	employee_name = live_name or fallback_employee_name or ""
	kes = evaluate_receipt(kesehatan_bytes, employee_name, targets["kesehatan"], "BPJS Kesehatan", ocr_fn=ocr_fn)
	kt = evaluate_receipt(kt_bytes, employee_name, targets["kt"], "BPJS Ketenagakerjaan", ocr_fn=ocr_fn)
	dup_warning = _find_duplicate_warning(doc_name, kesehatan_hash, kt_hash)
	verdict = combine_verdict(kes, kt, duplicate_warning=dup_warning)
	return {
		"targets": targets,
		"live_name": live_name,
		"kes": kes,
		"kt": kt,
		"dup_warning": dup_warning,
		"verdict": verdict,
		"kesehatan_hash": kesehatan_hash,
		"kt_hash": kt_hash,
	}


def _write_ocr_evaluation(doc, evaluation: dict) -> dict:
	targets = evaluation["targets"]
	kes = evaluation["kes"]
	kt = evaluation["kt"]
	verdict = evaluation["verdict"]
	live_name = evaluation["live_name"]
	if live_name and doc.employee_name != live_name:
		doc.employee_name = live_name

	doc.kesehatan_expected_amount = targets["kesehatan"]
	doc.kesehatan_detected_amount = kes["detected_amount"]
	doc.kesehatan_detected_name = kes["detected_name"]
	doc.kesehatan_name_score = kes["name_score"]
	doc.kesehatan_matched = 1 if kes["matched"] else 0
	doc.kesehatan_summary = kes["summary"]
	doc.kesehatan_ocr_text = kes["ocr_text"]
	doc.kesehatan_hash = evaluation["kesehatan_hash"]

	doc.kt_expected_amount = targets["kt"]
	doc.kt_detected_amount = kt["detected_amount"]
	doc.kt_detected_name = kt["detected_name"]
	doc.kt_name_score = kt["name_score"]
	doc.kt_matched = 1 if kt["matched"] else 0
	doc.kt_summary = kt["summary"]
	doc.kt_ocr_text = kt["ocr_text"]
	doc.kt_hash = evaluation["kt_hash"]

	doc.ocr_status = verdict["ocr_status"]
	doc.duplicate_warning = evaluation["dup_warning"]
	doc.match_summary = verdict["match_summary"]
	doc.review_status = verdict["review_status"]
	doc.auto_approved = verdict["auto_approved"]
	if verdict["auto_approved"]:
		doc.reviewed_by = None
		doc.reviewed_on = now_datetime()
	else:
		doc.reviewed_by = None
		doc.reviewed_on = None

	return verdict


def process_bpjs_proof_ocr(
	name: str,
	expected_kes_hash: str | None = None,
	expected_kt_hash: str | None = None,
) -> dict | None:
	"""Background worker job: run RapidOCR on saved receipts without blocking the employee submit request."""
	previous_user = frappe.session.user
	frappe.set_user("Administrator")
	try:
		if not frappe.db.exists(DOCTYPE, name):
			return None
		doc = frappe.get_doc(DOCTYPE, name)
		if _is_ocr_job_stale_or_reviewed(doc, expected_kes_hash, expected_kt_hash):
			return None

		kes_bytes = _read_attached_bytes(doc.kesehatan_image)
		kt_bytes = _read_attached_bytes(doc.kt_image)
		kes_hash = hashlib.sha256(kes_bytes).hexdigest()
		kt_hash = hashlib.sha256(kt_bytes).hexdigest()
		# Run OCR before acquiring the final fresh doc so concurrent re-uploads cannot race or get clobbered.
		evaluation = _compute_ocr_evaluation(
			doc.name,
			doc.employee,
			doc.employee_name,
			kes_bytes,
			kt_bytes,
			kes_hash,
			kt_hash,
		)

		doc = frappe.get_doc(DOCTYPE, name)
		if _is_ocr_job_stale_or_reviewed(doc, expected_kes_hash, expected_kt_hash):
			return None

		_write_ocr_evaluation(doc, evaluation)
		doc.flags.from_ocr_auto_review = True
		doc.flags.ignore_permissions = True
		doc.save()
		return _serialize_item(doc.as_dict())
	except Exception:
		frappe.log_error(
			title=f"BPJS OCR background failed: {name}",
			message=frappe.get_traceback(),
			reference_doctype=DOCTYPE,
			reference_name=name,
		)
		try:
			if frappe.db.exists(DOCTYPE, name):
				doc = frappe.get_doc(DOCTYPE, name)
				if doc.ocr_status == "Menunggu" and not _is_ocr_job_stale_or_reviewed(
					doc, expected_kes_hash, expected_kt_hash
				):
					doc.ocr_status = "Gagal Baca"
					doc.review_status = "Perlu Cek"
					doc.auto_approved = 0
					doc.match_summary = _("Gagal memproses OCR otomatis. Silakan klik Baca Ulang OCR atau periksa manual.")
					doc.flags.from_ocr_auto_review = True
					doc.flags.ignore_permissions = True
					doc.save()
		except Exception:
			pass
		return None
	finally:
		frappe.set_user(previous_user)


def _apply_ocr_results(doc, kesehatan_bytes: bytes, kt_bytes: bytes, kesehatan_hash: str, kt_hash: str, *, ocr_fn=None) -> dict:
	evaluation = _compute_ocr_evaluation(
		doc.name,
		doc.employee,
		doc.employee_name,
		kesehatan_bytes,
		kt_bytes,
		kesehatan_hash,
		kt_hash,
		ocr_fn=ocr_fn,
	)
	return _write_ocr_evaluation(doc, evaluation)


def _serialize_item(row: dict) -> dict:
	return {
		"name": row["name"],
		"employee": row.get("employee") or "",
		"employee_name": row.get("employee_name") or "",
		"company": row.get("company") or "",
		"outlet": row.get("outlet") or "",
		"period_month": row["period_month"],
		"submitted_at": str(row["submitted_at"]) if row.get("submitted_at") else None,
		"ocr_status": row["ocr_status"],
		"review_status": row["review_status"],
		"auto_approved": bool(row.get("auto_approved")),
		"kesehatan_matched": bool(row.get("kesehatan_matched")),
		"kesehatan_detected_amount": row.get("kesehatan_detected_amount") or 0,
		"kesehatan_expected_amount": row.get("kesehatan_expected_amount") or 0,
		"kesehatan_detected_name": row.get("kesehatan_detected_name") or "",
		"kesehatan_name_score": row.get("kesehatan_name_score") or 0,
		"kesehatan_summary": row.get("kesehatan_summary") or "",
		"kesehatan_image": row.get("kesehatan_image") or "",
		"kt_matched": bool(row.get("kt_matched")),
		"kt_detected_amount": row.get("kt_detected_amount") or 0,
		"kt_expected_amount": row.get("kt_expected_amount") or 0,
		"kt_detected_name": row.get("kt_detected_name") or "",
		"kt_name_score": row.get("kt_name_score") or 0,
		"kt_summary": row.get("kt_summary") or "",
		"kt_image": row.get("kt_image") or "",
		"match_summary": row.get("match_summary") or "",
		"duplicate_warning": row.get("duplicate_warning") or "",
		"review_note": row.get("review_note") or "",
		"reviewed_by": row.get("reviewed_by") or "",
		"reviewed_on": str(row["reviewed_on"]) if row.get("reviewed_on") else None,
	}


@frappe.whitelist(methods=["GET"])
def get_bpjs_proof_status() -> dict:
	"""Return current month upload status and recent history for the logged-in outlet crew."""
	employee = get_current_employee()
	emp_info = _require_outlet_employee(employee)
	period = _current_period()
	employee_name = emp_info.get("employee_name") or employee

	fields = [
		"name",
		"period_month",
		"submitted_at",
		"ocr_status",
		"review_status",
		"auto_approved",
		"kesehatan_matched",
		"kesehatan_image",
		"kt_matched",
		"kt_image",
		"review_note",
	]
	rows = frappe.get_all(
		DOCTYPE,
		filters={"employee": employee},
		fields=fields,
		order_by="period_month desc",
		limit=HISTORY_LIMIT,
		ignore_permissions=True,
	)

	def _crew_item(row: dict) -> dict:
		return {
			"name": row["name"],
			"period_month": row["period_month"],
			"submitted_at": str(row["submitted_at"]) if row.get("submitted_at") else None,
			"ocr_status": row["ocr_status"],
			"review_status": row["review_status"],
			"auto_approved": bool(row.get("auto_approved")),
			"kesehatan_matched": bool(row.get("kesehatan_matched")),
			"kesehatan_image": row.get("kesehatan_image") or "",
			"kt_matched": bool(row.get("kt_matched")),
			"kt_image": row.get("kt_image") or "",
			"review_note": row.get("review_note") or "",
		}

	history = [_crew_item(r) for r in rows]
	current = next((item for item in history if item["period_month"] == period), None)
	if not current:
		row = frappe.db.get_value(DOCTYPE, {"employee": employee, "period_month": period}, fields, as_dict=True)
		if row:
			current = _crew_item(row)

	window = get_bpjs_proof_window()
	window_open = is_bpjs_upload_window_open(nowdate())
	return {
		"employee": employee,
		"employee_name": employee_name,
		"period_month": period,
		"current_month": _current_period(),
		"current": current,
		"upload_window_open": window_open,
		"upload_window_start_day": window["open_day"],
		"upload_window_end_day": window["close_day"],
		"can_upload": window_open and (not current or current["review_status"] != "Disetujui"),
		"history": history,
	}


@frappe.whitelist(methods=["POST"])
def submit_bpjs_proof(kesehatan_photo: str, kt_photo: str, period_month: str | None = None) -> dict:
	"""Submit both monthly BPJS receipts (Kesehatan + Ketenagakerjaan) and run immediate OCR verification."""
	employee = get_current_employee()
	_require_outlet_employee(employee)
	if not is_bpjs_upload_window_open(nowdate()):
		window = get_bpjs_proof_window()
		frappe.throw(
			_("Upload bukti bayar BPJS hanya dibuka pada tanggal {0} sampai {1} setiap bulan.").format(
				window["open_day"], window["close_day"]
			)
		)
	period = _normalize_period(period_month)

	kes_bytes, kes_hash, kes_ext = validate_proof_image(kesehatan_photo, "Bukti BPJS Kesehatan")
	kt_bytes, kt_hash, kt_ext = validate_proof_image(kt_photo, "Bukti BPJS Ketenagakerjaan")

	if kes_hash == kt_hash:
		frappe.throw(_("Gambar BPJS Kesehatan dan BPJS Ketenagakerjaan tidak boleh file yang sama."))

	existing_name = frappe.db.get_value(DOCTYPE, {"employee": employee, "period_month": period}, "name")
	if existing_name:
		doc = frappe.get_doc(DOCTYPE, existing_name)
		if doc.review_status == "Disetujui":
			frappe.throw(_("Bukti bayar BPJS periode {0} sudah disetujui dan tidak perlu diunggah ulang.").format(period))
	else:
		doc = frappe.new_doc(DOCTYPE)
		doc.employee = employee
		doc.period_month = period
		# Placeholder URLs before first insert so private File attachments can link to doc.name cleanly.
		doc.kesehatan_image = "pending"
		doc.kt_image = "pending"
		doc.flags.ignore_permissions = True
		doc.insert()

	stamp = now_datetime().strftime("%Y%m%d%H%M%S")
	doc.kesehatan_image = _save_private_proof(kes_bytes, kes_ext, doc.name, f"bpjs-kesehatan-{period}-{stamp}")
	doc.kt_image = _save_private_proof(kt_bytes, kt_ext, doc.name, f"bpjs-kt-{period}-{stamp}")
	doc.submitted_at = now_datetime()
	doc.review_note = ""

	_reset_pending_ocr_fields(doc, kes_hash, kt_hash)
	doc.flags.from_ocr_auto_review = True
	doc.flags.ignore_permissions = True
	doc.save()

	frappe.enqueue(
		"custom_hr.api.bpjs_proof.process_bpjs_proof_ocr",
		queue="short",
		timeout=120,
		enqueue_after_commit=True,
		name=doc.name,
		expected_kes_hash=kes_hash,
		expected_kt_hash=kt_hash,
	)

	return _serialize_item(doc.as_dict())


@frappe.whitelist(methods=["POST"])
def recheck_bpjs_proof(name: str) -> dict:
	"""Re-run local RapidOCR verification on an existing BPJS Payment Proof (HR only)."""
	_require_hr()
	doc = frappe.get_doc(DOCTYPE, name)
	kes_bytes = _read_attached_bytes(doc.kesehatan_image)
	kt_bytes = _read_attached_bytes(doc.kt_image)
	kes_hash = hashlib.sha256(kes_bytes).hexdigest()
	kt_hash = hashlib.sha256(kt_bytes).hexdigest()

	if kes_hash == kt_hash:
		frappe.throw(_("Gambar BPJS Kesehatan dan BPJS Ketenagakerjaan identik."))

	previous_review = doc.review_status
	previous_reviewer = doc.reviewed_by
	previous_reviewed_on = doc.reviewed_on
	_apply_ocr_results(doc, kes_bytes, kt_bytes, kes_hash, kt_hash)

	# Preserve an explicit manual HR approval/rejection unless it was still Perlu Cek.
	if previous_review in ("Disetujui", "Ditolak") and previous_reviewer:
		doc.review_status = previous_review
		doc.auto_approved = 0
		doc.reviewed_by = previous_reviewer
		doc.reviewed_on = previous_reviewed_on

	doc.flags.from_ocr_auto_review = True
	doc.save()
	return _serialize_item(doc.as_dict())


@frappe.whitelist(methods=["POST"])
def review_bpjs_proof(name: str, status: str, note: str = "") -> dict:
	"""Manual HRD review action: Disetujui, Ditolak, or Perlu Cek."""
	_require_hr()
	if status not in REVIEW_STATUSES:
		frappe.throw(_("Status review harus salah satu dari: {0}.").format(", ".join(REVIEW_STATUSES)))
	doc = frappe.get_doc(DOCTYPE, name)
	doc.review_status = status
	doc.review_note = (note or "").strip()
	doc.save()
	return _serialize_item(doc.as_dict())


@frappe.whitelist(methods=["POST"])
def bulk_approve_bpjs_proofs(names) -> dict:
	"""Bulk-approve selected BPJS Payment Proof documents from Desk List View (HR only)."""
	_require_hr()
	if isinstance(names, str):
		names = json.loads(names)
	if not isinstance(names, list) or not names:
		frappe.throw(_("Pilih minimal satu dokumen bukti bayar BPJS."))

	approved = 0
	for docname in names:
		doc = frappe.get_doc(DOCTYPE, docname)
		if doc.review_status != "Disetujui":
			doc.review_status = "Disetujui"
			doc.save()
			approved += 1
	return {"approved": approved}


@frappe.whitelist(methods=["GET"])
def get_bpjs_proof_gallery(
	company: str | None = None,
	outlet: str | None = None,
	period_month: str | None = None,
	review_status: str | None = None,
	search: str | None = None,
	start: int = 0,
	page_length: int = 20,
) -> dict:
	"""Paginated gallery cards of BPJS Payment Proof records for HRD review."""
	_require_hr()
	start = max(0, cint(start))
	page_length = max(1, min(100, cint(page_length) or 20))

	filters: dict = {}
	if company:
		filters["company"] = company
	if outlet:
		filters["outlet"] = outlet
	if period_month:
		period = period_month.strip()
		if not PERIOD_RE.match(period):
			frappe.throw(_("Periode bulan harus berformat YYYY-MM, mis. 2026-12."))
		filters["period_month"] = period
	if review_status in REVIEW_STATUSES:
		filters["review_status"] = review_status

	or_filters = None
	if search and search.strip():
		like = f"%{search.strip()}%"
		or_filters = [
			[DOCTYPE, "employee_name", "like", like],
			[DOCTYPE, "employee", "like", like],
			[DOCTYPE, "outlet", "like", like],
		]

	fields = [
		"name",
		"employee",
		"employee_name",
		"company",
		"outlet",
		"period_month",
		"submitted_at",
		"ocr_status",
		"review_status",
		"auto_approved",
		"kesehatan_matched",
		"kesehatan_detected_amount",
		"kesehatan_expected_amount",
		"kesehatan_detected_name",
		"kesehatan_name_score",
		"kesehatan_summary",
		"kesehatan_image",
		"kt_matched",
		"kt_detected_amount",
		"kt_expected_amount",
		"kt_detected_name",
		"kt_name_score",
		"kt_summary",
		"kt_image",
		"match_summary",
		"duplicate_warning",
		"review_note",
		"reviewed_by",
		"reviewed_on",
	]

	rows = frappe.get_list(
		DOCTYPE,
		filters=filters,
		or_filters=or_filters,
		fields=fields,
		order_by="period_month desc, submitted_at desc, modified desc",
		start=start,
		page_length=page_length,
	)
	total = len(
		frappe.get_list(
			DOCTYPE,
			filters=filters,
			or_filters=or_filters,
			pluck="name",
			limit_page_length=0,
		)
	)
	return {
		"rows": [_serialize_item(r) for r in rows],
		"total": total,
		"current_month": _current_period(),
	}
