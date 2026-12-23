# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Laporan Attendance: rekap kehadiran per karyawan dan detail harian."""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import getdate

VIEW_SUMMARY = "Rekap per Karyawan"
VIEW_DETAIL = "Detail Harian"
STATUS_BUSINESS_TRIP = "Perjalanan Dinas"
GROOMING_MISSING = "Belum Grooming"


def execute(filters=None):
	filters = frappe._dict(filters or {})
	view_mode = filters.get("view_mode") or VIEW_SUMMARY
	_validate_filters(filters)

	rows = _fetch_attendance_rows(filters)
	columns = get_columns(view_mode)
	data = _build_summary_rows(rows) if view_mode == VIEW_SUMMARY else _build_detail_rows(rows)
	chart = _build_chart(rows)
	summary = _build_report_summary(rows)
	return columns, data, None, chart, summary


def _validate_filters(filters):
	from_date = filters.get("from_date")
	to_date = filters.get("to_date")
	if from_date and to_date and getdate(from_date) > getdate(to_date):
		frappe.throw(_("Dari Tanggal tidak boleh lebih besar dari Sampai Tanggal."))


def get_columns(view_mode=VIEW_SUMMARY):
	if view_mode == VIEW_DETAIL:
		return [
			{"fieldname": "attendance_date", "label": _("Tanggal"), "fieldtype": "Date", "width": 105},
			{
				"fieldname": "attendance",
				"label": _("No. Attendance"),
				"fieldtype": "Link",
				"options": "Attendance",
				"width": 165,
			},
			{
				"fieldname": "employee",
				"label": _("Employee"),
				"fieldtype": "Link",
				"options": "Employee",
				"width": 125,
			},
			{"fieldname": "employee_name", "label": _("Nama Karyawan"), "fieldtype": "Data", "width": 170},
			{
				"fieldname": "department",
				"label": _("Department"),
				"fieldtype": "Link",
				"options": "Department",
				"width": 145,
			},
			{
				"fieldname": "outlet",
				"label": _("Outlet"),
				"fieldtype": "Link",
				"options": "Outlet",
				"width": 135,
			},
			{
				"fieldname": "shift",
				"label": _("Shift"),
				"fieldtype": "Link",
				"options": "Shift Type",
				"width": 125,
			},
			{"fieldname": "status", "label": _("Status"), "fieldtype": "Data", "width": 125},
			{
				"fieldname": "leave_type",
				"label": _("Jenis Cuti / Izin"),
				"fieldtype": "Link",
				"options": "Leave Type",
				"width": 140,
			},
			{
				"fieldname": "travel_request",
				"label": _("Perjalanan Dinas"),
				"fieldtype": "Link",
				"options": "Travel Request",
				"width": 160,
			},
			{
				"fieldname": "leave_application",
				"label": _("Pengajuan Cuti"),
				"fieldtype": "Link",
				"options": "Leave Application",
				"width": 155,
			},
			{"fieldname": "grooming_status", "label": _("Review Grooming"), "fieldtype": "Data", "width": 130},
			{"fieldname": "nail_review_status", "label": _("Review Kuku"), "fieldtype": "Data", "width": 120},
			{"fieldname": "grooming_note", "label": _("Catatan Grooming"), "fieldtype": "Data", "width": 180},
			{
				"fieldname": "grooming_check",
				"label": _("Dokumen Grooming"),
				"fieldtype": "Link",
				"options": "Grooming Check",
				"width": 175,
			},
		]

	return [
		{
			"fieldname": "employee",
			"label": _("Employee"),
			"fieldtype": "Link",
			"options": "Employee",
			"width": 125,
		},
		{"fieldname": "employee_name", "label": _("Nama Karyawan"), "fieldtype": "Data", "width": 175},
		{
			"fieldname": "department",
			"label": _("Department"),
			"fieldtype": "Link",
			"options": "Department",
			"width": 150,
		},
		{
			"fieldname": "outlet",
			"label": _("Outlet"),
			"fieldtype": "Link",
			"options": "Outlet",
			"width": 140,
		},
		{"fieldname": "total_days", "label": _("Total Hari"), "fieldtype": "Int", "width": 95},
		{"fieldname": "present", "label": _("Hadir"), "fieldtype": "Int", "width": 85},
		{"fieldname": "absent", "label": _("Absent"), "fieldtype": "Int", "width": 85},
		{"fieldname": "on_leave", "label": _("Cuti / Izin"), "fieldtype": "Int", "width": 95},
		{"fieldname": "half_day", "label": _("Half Day"), "fieldtype": "Int", "width": 90},
		{"fieldname": "business_trip", "label": _("Dinas"), "fieldtype": "Int", "width": 80},
		{"fieldname": "attendance_rate", "label": _("% Kehadiran"), "fieldtype": "Percent", "width": 110},
		{"fieldname": "grooming_sesuai", "label": _("Grooming Sesuai"), "fieldtype": "Int", "width": 125},
		{
			"fieldname": "grooming_tidak_sesuai",
			"label": _("Grooming Tidak Sesuai"),
			"fieldtype": "Int",
			"width": 150,
		},
		{"fieldname": "grooming_menunggu", "label": _("Grooming Menunggu"), "fieldtype": "Int", "width": 135},
		{"fieldname": "nail_sesuai", "label": _("Kuku Sesuai"), "fieldtype": "Int", "width": 105},
		{"fieldname": "nail_tidak_sesuai", "label": _("Kuku Tidak Sesuai"), "fieldtype": "Int", "width": 135},
	]


def _fetch_attendance_rows(filters):
	conditions = ["att.docstatus = 1"]
	values = frappe._dict()

	if filters.get("company"):
		conditions.append("att.company = %(company)s")
		values.company = filters.company
	if filters.get("from_date"):
		conditions.append("att.attendance_date >= %(from_date)s")
		values.from_date = getdate(filters.from_date)
	if filters.get("to_date"):
		conditions.append("att.attendance_date <= %(to_date)s")
		values.to_date = getdate(filters.to_date)
	if filters.get("employee"):
		conditions.append("att.employee = %(employee)s")
		values.employee = filters.employee
	if filters.get("department"):
		conditions.append("COALESCE(NULLIF(att.department, ''), NULLIF(emp.department, '')) = %(department)s")
		values.department = filters.department
	if filters.get("outlet"):
		conditions.append("COALESCE(NULLIF(att.outlet_at_checkin, ''), NULLIF(emp.outlet, '')) = %(outlet)s")
		values.outlet = filters.outlet

	status_filter = filters.get("status")
	if status_filter and status_filter != STATUS_BUSINESS_TRIP:
		conditions.append("att.status = %(status)s")
		values.status = status_filter

	where_clause = " AND ".join(conditions)
	rows = frappe.db.sql(
		f"""
		SELECT
			att.name AS attendance,
			att.attendance_date,
			att.employee,
			COALESCE(NULLIF(att.employee_name, ''), emp.employee_name) AS employee_name,
			COALESCE(NULLIF(att.department, ''), NULLIF(emp.department, '')) AS department,
			COALESCE(NULLIF(att.outlet_at_checkin, ''), NULLIF(emp.outlet, '')) AS outlet,
			NULLIF(emp.outlet, '') AS employee_outlet,
			att.shift,
			att.status,
			att.leave_type,
			att.leave_application,
			COALESCE(NULLIF(att.travel_request, ''), NULLIF(att.perjalanan_dinas, '')) AS travel_request,
			att.perjalanan_dinas
		FROM `tabAttendance` att
		LEFT JOIN `tabEmployee` emp ON emp.name = att.employee
		WHERE {where_clause}
		ORDER BY att.attendance_date DESC, employee_name ASC, att.employee ASC
		""",
		values,
		as_dict=True,
	)

	if not rows:
		return []

	_attach_business_trip_fallback(rows)
	_attach_grooming_reviews(rows)

	if status_filter == STATUS_BUSINESS_TRIP:
		rows = [row for row in rows if _row_trip(row)]

	grooming_filter = filters.get("grooming_status")
	if grooming_filter:
		if grooming_filter == GROOMING_MISSING:
			rows = [row for row in rows if not row.get("grooming_check")]
		else:
			rows = [row for row in rows if row.get("grooming_status") == grooming_filter]

	return rows


def _attach_grooming_reviews(rows):
	"""Attach Grooming Check review status (body & nail) matched by (employee, attendance_date)."""
	if not rows or not frappe.db.exists("DocType", "Grooming Check"):
		return

	employees = tuple({row.employee for row in rows if row.employee})
	if not employees:
		return

	min_date = min(getdate(row.attendance_date) for row in rows)
	max_date = max(getdate(row.attendance_date) for row in rows)

	checks = frappe.db.sql(
		"""
		SELECT
			name,
			employee,
			grooming_date,
			review_status,
			review_note,
			nail_review_status,
			nail_review_note
		FROM `tabGrooming Check`
		WHERE employee IN %s
			AND grooming_date BETWEEN %s AND %s
		""",
		(employees, min_date, max_date),
		as_dict=True,
	)
	by_key = {(c.employee, getdate(c.grooming_date)): c for c in checks}

	for row in rows:
		check = by_key.get((row.employee, getdate(row.attendance_date)))
		if not check:
			row.grooming_check = None
			row.grooming_status = None
			row.nail_review_status = None
			row.grooming_note = None
			continue
		row.grooming_check = check.name
		row.grooming_status = check.review_status or None
		row.nail_review_status = check.nail_review_status or None
		notes = []
		if (check.review_note or "").strip():
			notes.append(check.review_note.strip())
		if (check.nail_review_note or "").strip():
			notes.append(f"Kuku: {check.nail_review_note.strip()}")
		row.grooming_note = " | ".join(notes) if notes else None


def _row_trip(row):
	return row.get("travel_request") or row.get("perjalanan_dinas")


def _apply_trip_ranges(missing_rows, trips):
	if not trips:
		return
	trips_by_employee = defaultdict(list)
	for trip in trips:
		trips_by_employee[trip.employee].append(
			(getdate(trip.from_date), getdate(trip.to_date), trip.trip_name)
		)
	for row in missing_rows:
		if _row_trip(row):
			continue
		att_date = getdate(row.attendance_date)
		for start, end, trip_name in trips_by_employee.get(row.employee, ()):
			if start <= att_date <= end:
				row.travel_request = trip_name
				break


def _attach_business_trip_fallback(rows):
	"""Fill missing business-trip reference from submitted Travel Request (or legacy Perjalanan Dinas)."""
	missing_rows = [row for row in rows if not _row_trip(row)]
	if not missing_rows:
		return

	employees = tuple({row.employee for row in missing_rows if row.employee})
	if not employees:
		return

	min_date = min(getdate(row.attendance_date) for row in missing_rows)
	max_date = max(getdate(row.attendance_date) for row in missing_rows)

	if (
		frappe.db.exists("DocType", "Travel Request")
		and frappe.db.has_column("Travel Request", "from_date")
		and frappe.db.has_column("Travel Request", "to_date")
	):
		tr_trips = frappe.db.sql(
			"""
			SELECT tr.employee, tr.name AS trip_name, tr.from_date, tr.to_date
			FROM `tabTravel Request` tr
			WHERE tr.docstatus = 1
				AND tr.employee IN %(employees)s
				AND tr.to_date >= %(min_date)s
				AND tr.from_date <= %(max_date)s
			UNION ALL
			SELECT pde.employee, tr.name AS trip_name, tr.from_date, tr.to_date
			FROM `tabTravel Request` tr
			INNER JOIN `tabPerjalanan Dinas Employee` pde
				ON pde.parent = tr.name AND pde.parenttype = 'Travel Request'
			WHERE tr.docstatus = 1
				AND pde.employee IN %(employees)s
				AND tr.to_date >= %(min_date)s
				AND tr.from_date <= %(max_date)s
			ORDER BY from_date DESC, trip_name DESC
			""",
			{"employees": employees, "min_date": min_date, "max_date": max_date},
			as_dict=True,
		)
		_apply_trip_ranges(missing_rows, tr_trips)

	still_missing = [row for row in missing_rows if not _row_trip(row)]
	if not still_missing or not frappe.db.exists("DocType", "Perjalanan Dinas"):
		return

	legacy_employees = tuple({row.employee for row in still_missing if row.employee})
	legacy_trips = frappe.db.sql(
		"""
		SELECT pde.employee, pd.name AS trip_name, pd.from_date, pd.to_date
		FROM `tabPerjalanan Dinas` pd
		INNER JOIN `tabPerjalanan Dinas Employee` pde
			ON pde.parent = pd.name AND pde.parenttype = 'Perjalanan Dinas'
		WHERE pd.docstatus = 1
			AND pde.employee IN %s
			AND pd.to_date >= %s
			AND pd.from_date <= %s
		ORDER BY pd.from_date DESC, pd.name DESC
		""",
		(legacy_employees, min_date, max_date),
		as_dict=True,
	)
	_apply_trip_ranges(still_missing, legacy_trips)


def _build_detail_rows(rows):
	return [
		frappe._dict(
			attendance_date=row.attendance_date,
			attendance=row.attendance,
			employee=row.employee,
			employee_name=row.employee_name,
			department=row.department,
			outlet=row.outlet,
			shift=row.shift,
			status=row.status,
			leave_type=row.leave_type,
			travel_request=_row_trip(row),
			leave_application=row.leave_application,
			grooming_status=row.get("grooming_status"),
			nail_review_status=row.get("nail_review_status"),
			grooming_note=row.get("grooming_note"),
			grooming_check=row.get("grooming_check"),
		)
		for row in rows
	]


def _build_summary_rows(rows):
	grouped = {}
	for row in rows:
		emp = row.employee
		entry = grouped.get(emp)
		if entry is None:
			entry = frappe._dict(
				employee=emp,
				employee_name=row.employee_name,
				department=row.department,
				outlet=row.employee_outlet or row.outlet,
				total_days=0,
				present=0,
				absent=0,
				on_leave=0,
				half_day=0,
				business_trip=0,
				attendance_rate=0.0,
				grooming_sesuai=0,
				grooming_tidak_sesuai=0,
				grooming_menunggu=0,
				nail_sesuai=0,
				nail_tidak_sesuai=0,
			)
			grouped[emp] = entry

		if not entry.department and row.department:
			entry.department = row.department
		if not entry.outlet and row.outlet:
			entry.outlet = row.outlet

		entry.total_days += 1
		if row.status == "Present":
			entry.present += 1
		elif row.status == "Absent":
			entry.absent += 1
		elif row.status == "On Leave":
			entry.on_leave += 1
		elif row.status == "Half Day":
			entry.half_day += 1

		if _row_trip(row):
			entry.business_trip += 1

		g_status = row.get("grooming_status")
		if g_status == "Sesuai":
			entry.grooming_sesuai += 1
		elif g_status == "Tidak Sesuai":
			entry.grooming_tidak_sesuai += 1
		elif g_status == "Menunggu":
			entry.grooming_menunggu += 1

		n_status = row.get("nail_review_status")
		if n_status == "Sesuai":
			entry.nail_sesuai += 1
		elif n_status == "Tidak Sesuai":
			entry.nail_tidak_sesuai += 1

	result = list(grouped.values())
	for entry in result:
		effective_present = entry.present + (0.5 * entry.half_day)
		entry.attendance_rate = (
			round((effective_present / entry.total_days) * 100.0, 1) if entry.total_days else 0.0
		)

	result.sort(key=lambda r: ((r.employee_name or "").lower(), r.employee or ""))
	return result


def _count_totals(rows):
	counts = frappe._dict(
		employees=len({row.employee for row in rows if row.employee}),
		total=len(rows),
		present=0,
		absent=0,
		on_leave=0,
		half_day=0,
		business_trip=0,
	)
	for row in rows:
		if row.status == "Present":
			counts.present += 1
		elif row.status == "Absent":
			counts.absent += 1
		elif row.status == "On Leave":
			counts.on_leave += 1
		elif row.status == "Half Day":
			counts.half_day += 1
		if _row_trip(row):
			counts.business_trip += 1
	return counts


def _build_report_summary(rows):
	counts = _count_totals(rows)
	return [
		{"value": counts.employees, "label": _("Total Karyawan"), "datatype": "Int", "indicator": "Blue"},
		{"value": counts.present, "label": _("Hadir"), "datatype": "Int", "indicator": "Green"},
		{"value": counts.absent, "label": _("Absent"), "datatype": "Int", "indicator": "Red"},
		{"value": counts.on_leave, "label": _("Cuti / Izin"), "datatype": "Int", "indicator": "Orange"},
		{"value": counts.half_day, "label": _("Half Day"), "datatype": "Int", "indicator": "Yellow"},
		{"value": counts.business_trip, "label": _("Dinas"), "datatype": "Int", "indicator": "Blue"},
	]


def _build_chart(rows):
	if not rows:
		return None
	counts = _count_totals(rows)
	return {
		"data": {
			"labels": [
				_("Hadir"),
				_("Absent"),
				_("Cuti / Izin"),
				_("Half Day"),
				_("Dinas"),
			],
			"datasets": [
				{
					"name": _("Jumlah Hari"),
					"values": [
						counts.present,
						counts.absent,
						counts.on_leave,
						counts.half_day,
						counts.business_trip,
					],
				}
			],
		},
		"type": "bar",
		"colors": ["#2f9e44", "#e03131", "#f08c00", "#fab005", "#1971c2"],
	}
