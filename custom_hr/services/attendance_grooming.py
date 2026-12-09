# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Two-way sync between Grooming Check review statuses and Attendance read-only summary fields."""

from __future__ import annotations

import frappe
from frappe.utils import getdate

SYNC_FIELDS = ("grooming_check", "grooming_review_status", "nail_review_status")


def _has_columns() -> bool:
	return all(frappe.db.has_column("Attendance", f) for f in SYNC_FIELDS)


def _format_values(check) -> dict:
	if not check:
		return {
			"grooming_check": None,
			"grooming_review_status": None,
			"nail_review_status": None,
		}
	return {
		"grooming_check": check.get("name") or None,
		"grooming_review_status": check.get("review_status") or None,
		"nail_review_status": check.get("nail_review_status") or None,
	}


def _lookup_check(employee: str, day, *, exclude_name: str | None = None):
	if not employee or not day or not frappe.db.exists("DocType", "Grooming Check"):
		return None
	filters = {"employee": employee, "grooming_date": getdate(day)}
	if exclude_name:
		filters["name"] = ["!=", exclude_name]
	rows = frappe.get_all(
		"Grooming Check",
		filters=filters,
		fields=["name", "review_status", "nail_review_status"],
		order_by="modified desc",
		limit=1,
		ignore_permissions=True,
	)
	return rows[0] if rows else None


def _apply_attendance_values(att, values: dict) -> None:
	if any((att.get(field) or None) != (val or None) for field, val in values.items()):
		frappe.db.set_value("Attendance", att.name, values, update_modified=False)


def fill_attendance_grooming(doc, method=None) -> None:
	"""Attendance validate / on_update_after_submit: fill grooming review summary from Grooming Check."""
	if not _has_columns():
		return
	check = _lookup_check(doc.get("employee"), doc.get("attendance_date"))
	for field, val in _format_values(check).items():
		setattr(doc, field, val)


def stamp_employee_date(employee: str, day, *, exclude_name: str | None = None) -> None:
	"""Update active Attendance rows for (employee, day) without re-submitting."""
	if not employee or not day or not _has_columns():
		return
	target_day = getdate(day)
	attendances = frappe.get_all(
		"Attendance",
		filters={"employee": employee, "attendance_date": target_day, "docstatus": ["!=", 2]},
		fields=["name", *SYNC_FIELDS],
		ignore_permissions=True,
	)
	if not attendances:
		return
	values = _format_values(_lookup_check(employee, target_day, exclude_name=exclude_name))
	for att in attendances:
		_apply_attendance_values(att, values)


def stamp_grooming_attendances(doc, method=None) -> None:
	"""Grooming Check after_insert / on_update: stamp review statuses onto matching Attendance rows."""
	if not doc.get("employee") or not doc.get("grooming_date"):
		return
	stamp_employee_date(doc.employee, doc.grooming_date)


def clear_grooming_attendances(doc, method=None) -> None:
	"""Grooming Check on_trash: unlink and clear Attendance rows so deletion is never blocked."""
	if not _has_columns():
		return
	if doc.get("employee") and doc.get("grooming_date"):
		stamp_employee_date(doc.employee, doc.grooming_date, exclude_name=doc.name)

	linked = frappe.get_all(
		"Attendance",
		filters={"grooming_check": doc.name},
		fields=["name", "docstatus"],
		ignore_permissions=True,
	)
	for row in linked:
		if row.docstatus == 2:
			frappe.db.set_value("Attendance", row.name, "grooming_check", None, update_modified=False)
		else:
			frappe.db.set_value("Attendance", row.name, _format_values(None), update_modified=False)


def sync_existing_attendances() -> int:
	"""Backfill grooming review summary fields onto existing Attendance records."""
	if not _has_columns() or not frappe.db.exists("DocType", "Grooming Check"):
		return 0

	checks = frappe.get_all(
		"Grooming Check",
		fields=["name", "employee", "grooming_date", "review_status", "nail_review_status"],
		order_by="modified asc",
		ignore_permissions=True,
	)
	by_key = {(c.employee, getdate(c.grooming_date)): c for c in checks if c.employee and c.grooming_date}
	if not by_key:
		return 0

	employees = sorted({emp for emp, _ in by_key})
	days = [day for _, day in by_key]
	attendances = frappe.get_all(
		"Attendance",
		filters={
			"employee": ["in", employees],
			"attendance_date": ["between", [min(days), max(days)]],
			"docstatus": ["!=", 2],
		},
		fields=["name", "employee", "attendance_date", *SYNC_FIELDS],
		ignore_permissions=True,
	)
	updated = 0
	for att in attendances:
		check = by_key.get((att.employee, getdate(att.attendance_date)))
		if not check:
			continue
		values = _format_values(check)
		if any((att.get(field) or None) != (val or None) for field, val in values.items()):
			frappe.db.set_value("Attendance", att.name, values, update_modified=False)
			updated += 1
	return updated
