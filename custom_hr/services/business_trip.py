# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Business trip (Perjalanan Dinas) lookup, check-in stamping, and penalty exemption."""

import frappe
from frappe.utils import getdate


def checkin_work_date(doc):
	"""Determine the shift work date for an Employee Checkin or probe."""
	day = doc.get("shift_work_date") or doc.get("shift_start") or doc.get("time")
	return getdate(day) if day else None


def active_business_trip(employee, work_date):
	"""Return submitted Perjalanan Dinas name covering employee on work_date, if any."""
	if not employee or not work_date or not getattr(frappe, "db", None):
		return None
	if not frappe.db.table_exists("Perjalanan Dinas"):
		return None
	day = getdate(work_date)
	rows = frappe.db.sql(
		"""
		SELECT pd.name
		FROM `tabPerjalanan Dinas` pd
		INNER JOIN `tabPerjalanan Dinas Employee` pde
			ON pde.parent = pd.name AND pde.parenttype = 'Perjalanan Dinas'
		WHERE pd.docstatus = 1
			AND pde.employee = %s
			AND pd.from_date <= %s
			AND pd.to_date >= %s
		ORDER BY pd.from_date DESC, pd.creation DESC
		LIMIT 1
		""",
		(employee, day, day),
		as_dict=True,
	)
	return rows[0].name if rows else None


def checkin_business_trip(doc):
	"""Resolve business trip for a check-in log or preflight probe without trusting client values."""
	if doc.get("name") and not (hasattr(doc, "is_new") and doc.is_new()):
		return doc.get("perjalanan_dinas") or None
	return active_business_trip(doc.get("employee"), checkin_work_date(doc))


def stamp_checkin(doc):
	"""Stamp server-resolved Perjalanan Dinas onto a new Employee Checkin."""
	if doc.get("name") and not (hasattr(doc, "is_new") and doc.is_new()):
		return doc.get("perjalanan_dinas") or None
	trip = active_business_trip(doc.get("employee"), checkin_work_date(doc))
	doc.perjalanan_dinas = trip
	return trip


def apply_to_attendance(doc, method=None):
	"""Attendance validate hook: stamp Perjalanan Dinas and exempt late_entry/early_exit."""
	trip = doc.get("perjalanan_dinas") or active_business_trip(doc.get("employee"), doc.get("attendance_date"))
	if trip:
		doc.perjalanan_dinas = trip
		doc.late_entry = 0
		doc.early_exit = 0
		doc.late_entry_duration = ""
		doc.early_exit_duration = ""
