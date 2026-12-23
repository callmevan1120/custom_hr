# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Business trip (Travel Request + legacy Perjalanan Dinas) lookup, stamping, and penalty exemption."""

import frappe
from frappe.utils import getdate


def checkin_work_date(doc):
	"""Determine the shift work date for an Employee Checkin or probe."""
	day = doc.get("shift_work_date") or doc.get("shift_start") or doc.get("time")
	return getdate(day) if day else None


def active_travel_request(employee, work_date):
	"""Return submitted Travel Request name covering employee (primary or additional) on work_date."""
	if not employee or not work_date or not getattr(frappe, "db", None):
		return None
	if not (
		frappe.db.table_exists("Travel Request")
		and frappe.db.has_column("Travel Request", "from_date")
		and frappe.db.has_column("Travel Request", "to_date")
	):
		return None
	day = getdate(work_date)
	rows = frappe.db.sql(
		"""
		SELECT tr.name
		FROM `tabTravel Request` tr
		WHERE tr.docstatus = 1
			AND tr.from_date <= %(day)s
			AND tr.to_date >= %(day)s
			AND (
				tr.employee = %(employee)s
				OR EXISTS (
					SELECT 1
					FROM `tabPerjalanan Dinas Employee` pde
					WHERE pde.parent = tr.name
						AND pde.parenttype = 'Travel Request'
						AND pde.employee = %(employee)s
				)
			)
		ORDER BY tr.from_date DESC, tr.creation DESC
		LIMIT 1
		""",
		{"employee": employee, "day": day},
		as_dict=True,
	)
	return rows[0].name if rows else None


def _active_legacy_perjalanan_dinas(employee, work_date):
	"""Read-only fallback for historical submitted Perjalanan Dinas documents."""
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


def active_business_trip(employee, work_date):
	"""Return submitted Travel Request (or legacy Perjalanan Dinas) covering employee on work_date."""
	return active_travel_request(employee, work_date) or _active_legacy_perjalanan_dinas(employee, work_date)


def checkin_business_trip(doc):
	"""Resolve business trip for a check-in log or preflight probe without trusting client values."""
	if doc.get("name") and not (hasattr(doc, "is_new") and doc.is_new()):
		return doc.get("travel_request") or doc.get("perjalanan_dinas") or None
	return active_business_trip(doc.get("employee"), checkin_work_date(doc))


def stamp_checkin(doc):
	"""Stamp server-resolved Travel Request (or legacy Perjalanan Dinas) onto a new Employee Checkin."""
	if doc.get("name") and not (hasattr(doc, "is_new") and doc.is_new()):
		return doc.get("travel_request") or doc.get("perjalanan_dinas") or None
	employee = doc.get("employee")
	work_date = checkin_work_date(doc)
	tr = active_travel_request(employee, work_date)
	legacy = None if tr else _active_legacy_perjalanan_dinas(employee, work_date)
	doc.travel_request = tr
	doc.perjalanan_dinas = legacy
	return tr or legacy


def apply_to_attendance(doc, method=None):
	"""Attendance validate hook: stamp Travel Request (or legacy Perjalanan Dinas) and exempt penalties."""
	employee = doc.get("employee")
	att_date = doc.get("attendance_date")
	tr = doc.get("travel_request") or active_travel_request(employee, att_date)
	legacy = None if tr else (doc.get("perjalanan_dinas") or _active_legacy_perjalanan_dinas(employee, att_date))
	if tr:
		doc.travel_request = tr
	elif legacy:
		doc.perjalanan_dinas = legacy
	if tr or legacy:
		doc.late_entry = 0
		doc.early_exit = 0
		doc.late_entry_duration = ""
		doc.early_exit_duration = ""
