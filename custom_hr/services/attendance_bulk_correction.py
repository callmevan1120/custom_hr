# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Bulk Attendance correction for HR (cancel mistaken Absents or change status in bulk)."""

from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils import cint, getdate

from custom_hr.api.roster import HR_ROLES

ACTION_CANCEL = "cancel"
ACTION_CHANGE_STATUS = "change_status"
VALID_ACTIONS = {ACTION_CANCEL, ACTION_CHANGE_STATUS}
VALID_STATUSES = {"Present", "Absent", "Half Day", "On Leave"}
MAX_PREVIEW_ROWS = 10


def _require_hr():
	if frappe.session.user == "Administrator":
		return
	if not (set(HR_ROLES) & set(frappe.get_roles())):
		frappe.throw(_("Hanya HR yang dapat menjalankan koreksi kehadiran massal."), frappe.PermissionError)
	if not frappe.has_permission("Attendance", "cancel") or not frappe.has_permission("Attendance", "submit"):
		frappe.throw(
			_("Anda memerlukan izin Submit dan Cancel pada dokumen Attendance."),
			frappe.PermissionError,
		)


def _parse_names(raw) -> list[str]:
	if not raw:
		return []
	if isinstance(raw, str):
		try:
			parsed = json.loads(raw)
			if isinstance(parsed, list):
				return [str(x).strip() for x in parsed if str(x).strip()]
		except Exception:
			pass
		return [part.strip() for part in raw.split(",") if part.strip()]
	if isinstance(raw, (list, tuple, set)):
		return [str(x).strip() for x in raw if str(x).strip()]
	return []


def _validate_date_range(from_date, to_date) -> None:
	if from_date and to_date and getdate(from_date) > getdate(to_date):
		frappe.throw(_("Dari Tanggal tidak boleh lebih besar dari Sampai Tanggal."))


def find_target_attendances(
	*,
	attendance_names=None,
	from_date=None,
	to_date=None,
	company: str | None = None,
	department: str | None = None,
	outlet: str | None = None,
	employee: str | None = None,
	current_status: str | None = None,
) -> list[dict]:
	"""Return submitted Attendance rows matching either explicit names or filter criteria."""
	names = _parse_names(attendance_names)
	conditions = ["att.docstatus = 1"]
	values = frappe._dict()

	if names:
		conditions.append("att.name IN %(names)s")
		values.names = tuple(names)
	else:
		_validate_date_range(from_date, to_date)
		if not (from_date or to_date or employee):
			frappe.throw(_("Pilih minimal rentang tanggal atau Employee untuk filter koreksi massal."))
		if from_date:
			conditions.append("att.attendance_date >= %(from_date)s")
			values.from_date = getdate(from_date)
		if to_date:
			conditions.append("att.attendance_date <= %(to_date)s")
			values.to_date = getdate(to_date)
		if company:
			conditions.append("att.company = %(company)s")
			values.company = company
		if department:
			conditions.append("COALESCE(NULLIF(att.department, ''), NULLIF(emp.department, '')) = %(department)s")
			values.department = department
		if outlet:
			conditions.append("COALESCE(NULLIF(att.outlet_at_checkin, ''), NULLIF(emp.outlet, '')) = %(outlet)s")
			values.outlet = outlet
		if employee:
			conditions.append("att.employee = %(employee)s")
			values.employee = employee
		if current_status:
			conditions.append("att.status = %(current_status)s")
			values.current_status = current_status

	where_clause = " AND ".join(conditions)
	return frappe.db.sql(
		f"""
		SELECT
			att.name,
			att.employee,
			COALESCE(NULLIF(att.employee_name, ''), emp.employee_name) AS employee_name,
			att.attendance_date,
			att.status,
			att.leave_type,
			att.leave_application,
			COALESCE(NULLIF(att.department, ''), NULLIF(emp.department, '')) AS department,
			COALESCE(NULLIF(att.outlet_at_checkin, ''), NULLIF(emp.outlet, '')) AS outlet
		FROM `tabAttendance` att
		LEFT JOIN `tabEmployee` emp ON emp.name = att.employee
		WHERE {where_clause}
		ORDER BY att.attendance_date DESC, employee_name ASC, att.name ASC
		""",
		values,
		as_dict=True,
	)


@frappe.whitelist()
def preview_bulk_correction(
	attendance_names=None,
	from_date=None,
	to_date=None,
	company: str | None = None,
	department: str | None = None,
	outlet: str | None = None,
	employee: str | None = None,
	current_status: str | None = None,
) -> dict:
	"""Preview submitted Attendance records that would be affected by bulk correction."""
	_require_hr()
	rows = find_target_attendances(
		attendance_names=attendance_names,
		from_date=from_date,
		to_date=to_date,
		company=company,
		department=department,
		outlet=outlet,
		employee=employee,
		current_status=current_status,
	)
	leave_linked = sum(1 for r in rows if r.get("leave_application"))
	return {
		"count": len(rows),
		"leave_linked_count": leave_linked,
		"sample": [
			{
				"name": r.name,
				"employee": r.employee,
				"employee_name": r.employee_name,
				"attendance_date": str(r.attendance_date),
				"status": r.status,
				"department": r.department,
				"outlet": r.outlet,
				"leave_application": r.leave_application,
			}
			for r in rows[:MAX_PREVIEW_ROWS]
		],
	}


def _cancel_without_noise(doc) -> None:
	saved_log = list(getattr(frappe.local, "message_log", None) or [])
	try:
		doc.cancel()
	finally:
		if hasattr(frappe.local, "message_log"):
			frappe.local.message_log = saved_log


def _correct_one_attendance(
	att_name: str,
	*,
	action: str,
	reason: str,
	new_status: str | None = None,
	leave_type: str | None = None,
	clear_penalties: bool = False,
) -> dict:
	old_doc = frappe.get_doc("Attendance", att_name)
	if cint(old_doc.docstatus) != 1:
		return {"status": "skipped", "reason": "not_submitted"}
	if old_doc.get("leave_application"):
		return {"status": "skipped", "reason": "linked_to_leave_application"}

	if action == ACTION_CANCEL:
		_cancel_without_noise(old_doc)
		old_doc.add_comment("Comment", _("Dibatalkan melalui Koreksi Kehadiran Massal: {0}").format(reason))
		return {"status": "processed", "name": old_doc.name}

	# action == ACTION_CHANGE_STATUS
	same_status = old_doc.status == new_status
	same_leave = (new_status not in ("On Leave", "Half Day")) or ((old_doc.leave_type or "") == (leave_type or ""))
	has_penalties = bool(
		cint(old_doc.get("late_entry"))
		or cint(old_doc.get("early_exit"))
		or cint(old_doc.get("missing_checkout"))
	)
	if same_status and same_leave and not (clear_penalties and has_penalties):
		return {"status": "skipped", "reason": "unchanged"}

	linked_checkins = frappe.get_all(
		"Employee Checkin",
		filters={"attendance": old_doc.name},
		pluck="name",
	)
	old_status = old_doc.status
	_cancel_without_noise(old_doc)
	old_doc.add_comment(
		"Comment",
		_("Dibatalkan untuk Koreksi Kehadiran Massal ({0} -> {1}): {2}").format(old_status, new_status, reason),
	)

	new_doc = frappe.copy_doc(old_doc)
	new_doc.amended_from = old_doc.name
	new_doc.status = new_status
	new_doc.leave_application = None
	new_doc.leave_type = leave_type if new_status in ("On Leave", "Half Day") else None
	if new_status != "Half Day":
		new_doc.half_day_status = None
		new_doc.modify_half_day_status = 0
	if clear_penalties or new_status in ("Absent", "On Leave"):
		new_doc.late_entry = 0
		new_doc.early_exit = 0
		new_doc.missing_checkout = 0
		new_doc.late_entry_duration = ""
		new_doc.early_exit_duration = ""
		new_doc.flags.clear_missing_checkout = True

	new_doc.insert()
	new_doc.submit()
	new_doc.add_comment(
		"Comment",
		_("Koreksi Kehadiran Massal ({0} -> {1}): {2}").format(old_status, new_status, reason),
	)

	for ck_name in linked_checkins:
		frappe.db.set_value("Employee Checkin", ck_name, "attendance", new_doc.name, update_modified=False)

	return {"status": "processed", "old_name": old_doc.name, "new_name": new_doc.name}


@frappe.whitelist()
def apply_bulk_correction(
	action: str,
	reason: str,
	attendance_names=None,
	from_date=None,
	to_date=None,
	company: str | None = None,
	department: str | None = None,
	outlet: str | None = None,
	employee: str | None = None,
	current_status: str | None = None,
	new_status: str | None = None,
	leave_type: str | None = None,
	clear_penalties=0,
) -> dict:
	"""Execute bulk Attendance cancel or status change with per-row savepoints and audit comments."""
	_require_hr()
	action = (action or "").strip()
	reason = (reason or "").strip()
	if action not in VALID_ACTIONS:
		frappe.throw(_("Aksi koreksi massal tidak valid."))
	if not reason:
		frappe.throw(_("Alasan koreksi wajib diisi."))

	if action == ACTION_CHANGE_STATUS:
		new_status = (new_status or "").strip()
		if new_status not in VALID_STATUSES:
			frappe.throw(_("Status kehadiran baru tidak valid."))
		if new_status == "On Leave" and not (leave_type or "").strip():
			frappe.throw(_("Leave Type wajib diisi jika mengubah status ke On Leave."))

	rows = find_target_attendances(
		attendance_names=attendance_names,
		from_date=from_date,
		to_date=to_date,
		company=company,
		department=department,
		outlet=outlet,
		employee=employee,
		current_status=current_status,
	)
	summary = {
		"total": len(rows),
		"processed": 0,
		"skipped": 0,
		"skipped_leave": 0,
		"errors": 0,
		"error_details": [],
	}
	if not rows:
		return summary

	clear_penalties_flag = bool(cint(clear_penalties))
	for row in rows:
		frappe.db.savepoint("bulk_attendance_correction")
		try:
			res = _correct_one_attendance(
				row.name,
				action=action,
				reason=reason,
				new_status=new_status,
				leave_type=(leave_type or "").strip() or None,
				clear_penalties=clear_penalties_flag,
			)
			if res.get("status") == "processed":
				summary["processed"] += 1
			else:
				summary["skipped"] += 1
				if res.get("reason") == "linked_to_leave_application":
					summary["skipped_leave"] += 1
		except Exception as exc:
			frappe.db.rollback(save_point="bulk_attendance_correction")
			summary["errors"] += 1
			if len(summary["error_details"]) < 10:
				summary["error_details"].append(f"{row.name} ({row.employee_name}): {exc}")
			frappe.log_error(
				title=f"Koreksi Kehadiran Massal gagal: {row.name}",
				message=frappe.get_traceback(),
				reference_doctype="Attendance",
				reference_name=row.name,
				defer_insert=True,
			)

	return summary
