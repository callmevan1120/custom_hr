# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Rekap Perjalanan Dinas: ringkasan surat tugas per karyawan beserta realisasi check-in dan kehadiran."""

import frappe
from frappe import _
from frappe.utils import date_diff, getdate


def execute(filters=None):
	filters = frappe._dict(filters or {})
	columns = get_columns()
	data = get_data(filters)
	summary = get_summary(data)
	return columns, data, None, None, summary


def get_columns():
	return [
		{"fieldname": "perjalanan_dinas", "label": _("No. Dokumen"), "fieldtype": "Link", "options": "Perjalanan Dinas", "width": 165},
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
	conditions = ["pd.docstatus = 1"]
	params = []
	if filters.get("company"):
		conditions.append("pd.company = %s")
		params.append(filters.company)
	if filters.get("from_date"):
		conditions.append("pd.to_date >= %s")
		params.append(getdate(filters.from_date))
	if filters.get("to_date"):
		conditions.append("pd.from_date <= %s")
		params.append(getdate(filters.to_date))
	if filters.get("employee"):
		conditions.append("pde.employee = %s")
		params.append(filters.employee)
	if filters.get("outlet"):
		conditions.append("pde.outlet = %s")
		params.append(filters.outlet)
	if filters.get("perjalanan_dinas"):
		conditions.append("pd.name = %s")
		params.append(filters.perjalanan_dinas)

	where_clause = " AND ".join(conditions)
	rows = frappe.db.sql(
		f"""
		SELECT
			pd.name AS perjalanan_dinas,
			pd.company,
			pde.employee,
			pde.employee_name,
			pde.department,
			pde.outlet,
			pd.from_date,
			pd.to_date,
			pd.total_days,
			pd.destination,
			pd.purpose
		FROM `tabPerjalanan Dinas` pd
		INNER JOIN `tabPerjalanan Dinas Employee` pde
			ON pde.parent = pd.name AND pde.parenttype = 'Perjalanan Dinas'
		WHERE {where_clause}
		ORDER BY pd.from_date DESC, pd.name DESC, pde.idx ASC
		""",
		tuple(params),
		as_dict=True,
	)
	if not rows:
		return []

	employees = tuple({row.employee for row in rows})
	min_date = min(getdate(row.from_date) for row in rows)
	max_date = max(getdate(row.to_date) for row in rows)

	checkins = frappe.db.sql(
		"""
		SELECT
			employee,
			log_type,
			COALESCE(shift_work_date, DATE(time)) AS work_date,
			perjalanan_dinas
		FROM `tabEmployee Checkin`
		WHERE employee IN %s
			AND DATE(time) BETWEEN DATE_SUB(%s, INTERVAL 1 DAY) AND DATE_ADD(%s, INTERVAL 1 DAY)
		""",
		(employees, min_date, max_date),
		as_dict=True,
	)

	attendances = frappe.db.sql(
		"""
		SELECT employee, attendance_date, status, perjalanan_dinas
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
			and (c.perjalanan_dinas == row.perjalanan_dinas or (c.work_date and start <= getdate(c.work_date) <= end))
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
	trips = {row.perjalanan_dinas for row in data}
	employees = {row.employee for row in data}
	total_days = sum(int(row.total_days or 0) for row in data)
	return [
		{"value": len(trips), "label": _("Total Dokumen Dinas"), "datatype": "Int"},
		{"value": len(employees), "label": _("Karyawan Terlibat"), "datatype": "Int"},
		{"value": total_days, "label": _("Total Hari-Orang"), "datatype": "Int"},
	]
