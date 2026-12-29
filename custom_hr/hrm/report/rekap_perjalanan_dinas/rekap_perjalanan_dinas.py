# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Rekap Perjalanan Dinas: ringkasan surat tugas per karyawan beserta realisasi check-in dan kehadiran."""

import frappe
from frappe import _
from frappe.utils import add_days, date_diff, getdate


def execute(filters=None):
	filters = frappe._dict(filters or {})
	columns = get_columns()
	data = get_data(filters)
	summary = get_summary(data)
	return columns, data, None, None, summary


def get_columns():
	return [
		{"fieldname": "travel_request", "label": _("No. Dokumen"), "fieldtype": "Link", "options": "Travel Request", "width": 165},
		{"fieldname": "company", "label": _("Company"), "fieldtype": "Link", "options": "Company", "width": 140},
		{"fieldname": "employee", "label": _("Employee"), "fieldtype": "Link", "options": "Employee", "width": 120},
		{"fieldname": "employee_name", "label": _("Nama Karyawan"), "fieldtype": "Data", "width": 160},
		{"fieldname": "department", "label": _("Department"), "fieldtype": "Link", "options": "Department", "width": 130},
		{"fieldname": "outlet", "label": _("Outlet"), "fieldtype": "Link", "options": "Outlet", "width": 130},
		{"fieldname": "from_date", "label": _("Tanggal Mulai"), "fieldtype": "Date", "width": 110},
		{"fieldname": "to_date", "label": _("Tanggal Selesai"), "fieldtype": "Date", "width": 110},
		{"fieldname": "total_days", "label": _("Hari Dinas"), "fieldtype": "Int", "width": 90},
		{"fieldname": "destination", "label": _("Tujuan"), "fieldtype": "Data", "width": 160},
		{"fieldname": "purpose", "label": _("Keperluan"), "fieldtype": "Data", "width": 200},
		{"fieldname": "checkin_count", "label": _("Check-in (IN)"), "fieldtype": "Int", "width": 100},
		{"fieldname": "checkout_count", "label": _("Check-out (OUT)"), "fieldtype": "Int", "width": 110},
		{"fieldname": "attendance_present", "label": _("Hari Hadir"), "fieldtype": "Int", "width": 95},
	]


def get_data(filters):
	if not (
		frappe.db.table_exists("Travel Request")
		and frappe.db.has_column("Travel Request", "from_date")
		and frappe.db.has_column("Travel Request", "to_date")
	):
		return []

	conditions = ["1 = 1"]
	params = []
	if filters.get("company"):
		conditions.append("t.company = %s")
		params.append(filters.company)
	if filters.get("from_date"):
		conditions.append("t.to_date >= %s")
		params.append(getdate(filters.from_date))
	if filters.get("to_date"):
		conditions.append("t.from_date <= %s")
		params.append(getdate(filters.to_date))
	if filters.get("employee"):
		conditions.append("t.employee = %s")
		params.append(filters.employee)
	if filters.get("outlet"):
		conditions.append("t.outlet = %s")
		params.append(filters.outlet)
	trip_filter = filters.get("travel_request") or filters.get("perjalanan_dinas")
	if trip_filter:
		conditions.append("t.travel_request = %s")
		params.append(trip_filter)

	where_clause = " AND ".join(conditions)
	rows = frappe.db.sql(
		f"""
		SELECT
			t.travel_request,
			t.company,
			t.employee,
			t.employee_name,
			t.department,
			t.outlet,
			t.from_date,
			t.to_date,
			t.total_days,
			t.destination,
			t.purpose
		FROM (
			SELECT
				tr.name AS travel_request,
				tr.company,
				tr.employee,
				COALESCE(NULLIF(tr.employee_name, ''), emp.employee_name) AS employee_name,
				emp.department,
				emp.outlet,
				tr.from_date,
				tr.to_date,
				tr.total_days,
				tr.destination,
				COALESCE(NULLIF(tr.description, ''), NULLIF(tr.purpose_of_travel, ''), '') AS purpose,
				0 AS sort_idx
			FROM `tabTravel Request` tr
			LEFT JOIN `tabEmployee` emp ON emp.name = tr.employee
			WHERE tr.docstatus = 1
				AND tr.from_date IS NOT NULL
				AND tr.to_date IS NOT NULL
			UNION ALL
			SELECT
				tr.name AS travel_request,
				tr.company,
				pde.employee,
				COALESCE(NULLIF(pde.employee_name, ''), emp.employee_name) AS employee_name,
				COALESCE(NULLIF(pde.department, ''), emp.department) AS department,
				COALESCE(NULLIF(pde.outlet, ''), emp.outlet) AS outlet,
				tr.from_date,
				tr.to_date,
				tr.total_days,
				tr.destination,
				COALESCE(NULLIF(tr.description, ''), NULLIF(tr.purpose_of_travel, ''), '') AS purpose,
				pde.idx AS sort_idx
			FROM `tabTravel Request` tr
			INNER JOIN `tabPerjalanan Dinas Employee` pde
				ON pde.parent = tr.name AND pde.parenttype = 'Travel Request'
			LEFT JOIN `tabEmployee` emp ON emp.name = pde.employee
			WHERE tr.docstatus = 1
				AND tr.from_date IS NOT NULL
				AND tr.to_date IS NOT NULL
		) t
		WHERE {where_clause}
		ORDER BY t.from_date DESC, t.travel_request DESC, t.sort_idx ASC
		""",
		tuple(params),
		as_dict=True,
	)
	if not rows:
		return []

	employees = tuple({row.employee for row in rows})
	min_date = min(getdate(row.from_date) for row in rows)
	max_date = max(getdate(row.to_date) for row in rows)

	checkin_from = f"{add_days(min_date, -1)} 00:00:00"
	checkin_to_exclusive = f"{add_days(max_date, 2)} 00:00:00"
	checkins = frappe.db.sql(
		"""
		SELECT
			employee,
			log_type,
			COALESCE(shift_work_date, DATE(time)) AS work_date,
			travel_request
		FROM `tabEmployee Checkin`
		WHERE employee IN %s
			AND time >= %s
			AND time < %s
		""",
		(employees, checkin_from, checkin_to_exclusive),
		as_dict=True,
	)

	attendances = frappe.db.sql(
		"""
		SELECT employee, attendance_date, status, travel_request
		FROM `tabAttendance`
		WHERE docstatus = 1
			AND employee IN %s
			AND attendance_date BETWEEN %s AND %s
		""",
		(employees, min_date, max_date),
		as_dict=True,
	)

	for row in rows:
		start = getdate(row.from_date)
		end = getdate(row.to_date)
		row.total_days = row.total_days or (date_diff(end, start) + 1)
		matching_logs = [
			c for c in checkins
			if c.employee == row.employee
			and (c.travel_request == row.travel_request or (c.work_date and start <= getdate(c.work_date) <= end))
		]
		row.checkin_count = sum(1 for c in matching_logs if c.log_type == "IN")
		row.checkout_count = sum(1 for c in matching_logs if c.log_type == "OUT")
		row.attendance_present = sum(
			1 for a in attendances
			if a.employee == row.employee
			and start <= getdate(a.attendance_date) <= end
			and a.status in ("Present", "Half Day")
		)
	return rows


def get_summary(data):
	trips = {row.travel_request for row in data}
	employees = {row.employee for row in data}
	total_days = sum(int(row.total_days or 0) for row in data)
	return [
		{"value": len(trips), "label": _("Total Dokumen Dinas"), "datatype": "Int"},
		{"value": len(employees), "label": _("Karyawan Terlibat"), "datatype": "Int"},
		{"value": total_days, "label": _("Total Hari-Orang"), "datatype": "Int"},
	]
