# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Rekap biaya gaji per departemen dari Salary Slip submitted."""

import frappe
from frappe import _
from frappe.utils import flt, get_first_day, get_last_day, getdate

COMPONENTS = {
	"basic": ("Basic", "Gaji Pokok", "Gaji Harian", "Harian Proporsional"),
	"tunjangan": (
		"Tunjangan Tetap",
		"Tunjangan Jabatan",
		"Tunjangan Shift",
		"Tunjangan Transport",
		"Tunjangan Harian",
		"Tunjangan Tempat Tinggal",
		"Uang Makan",
		"Resiko",
	),
	"lembur": ("Lembur", "Lembur Reguler", "Lembur Holiday", "Lembur Driver", "Upah Lembur"),
}
NO_DEPARTMENT = "(tanpa departemen)"


def execute(filters=None):
	frappe.has_permission("Salary Slip", "read", throw=True)
	filters = filters or {}
	from_date = getdate(filters.get("from_date") or get_first_day(getdate()))
	to_date = getdate(filters.get("to_date") or get_last_day(getdate()))
	company = filters.get("company")

	columns = [
		{"fieldname": "department", "label": _("Departemen"), "fieldtype": "Data", "width": 220},
		{"fieldname": "employees", "label": _("Karyawan"), "fieldtype": "Int", "width": 90},
		{"fieldname": "basic", "label": _("Pokok"), "fieldtype": "Currency", "options": "currency", "width": 130},
		{"fieldname": "tunjangan", "label": _("Tunjangan"), "fieldtype": "Currency", "options": "currency", "width": 130},
		{"fieldname": "lembur", "label": _("Lembur"), "fieldtype": "Currency", "options": "currency", "width": 120},
		{"fieldname": "lain_lain", "label": _("Lain-lain"), "fieldtype": "Currency", "options": "currency", "width": 120},
		{"fieldname": "gross", "label": _("Total Bruto"), "fieldtype": "Currency", "options": "currency", "width": 130},
		{"fieldname": "deduction", "label": _("Potongan"), "fieldtype": "Currency", "options": "currency", "width": 120},
		{"fieldname": "net", "label": _("Dibayarkan"), "fieldtype": "Currency", "options": "currency", "width": 130},
	]

	params = {"from_date": from_date, "to_date": to_date}
	company_condition = ""
	if company:
		company_condition = "AND ss.company = %(company)s"
		params["company"] = company

	from custom_hr.services.payroll_access import employee_scope_sql

	scope_cond = employee_scope_sql("e")
	scope_clause = f"AND {scope_cond}" if scope_cond else ""

	# Payroll periods run 26th..25th (same cutoff rule as Rekap BPJS & Rekap PPh 21), so filter by end_date.
	slips = frappe.db.sql(
		f"""
		SELECT ss.name, ss.employee, ss.gross_pay, ss.total_deduction, ss.net_pay,
			COALESCE(e.department, '') AS department
		FROM `tabSalary Slip` ss
		JOIN tabEmployee e ON e.name = ss.employee
		WHERE ss.docstatus = 1
			AND ss.end_date BETWEEN %(from_date)s AND %(to_date)s
			{company_condition}
			{scope_clause}
		""",
		params,
		as_dict=True,
	)
	if not slips:
		return columns, [], None, None, []

	all_components = tuple(comp for names in COMPONENTS.values() for comp in names)
	earnings = frappe.db.sql(
		"""
		SELECT sd.parent, sd.salary_component, SUM(sd.amount) AS amount
		FROM `tabSalary Detail` sd
		WHERE sd.parent IN %(parents)s
			AND sd.parentfield = 'earnings'
			AND sd.salary_component IN %(components)s
		GROUP BY sd.parent, sd.salary_component
		""",
		{
			"parents": tuple(slip.name for slip in slips),
			"components": all_components,
		},
		as_dict=True,
	)
	earn_map = {}
	for row in earnings:
		earn_map.setdefault(row.parent, {})[row.salary_component] = flt(row.amount)

	group = {}
	for slip in slips:
		key = slip.department or NO_DEPARTMENT
		bucket = group.setdefault(
			key,
			{
				"employees": 0,
				"basic": 0.0,
				"tunjangan": 0.0,
				"lembur": 0.0,
				"lain_lain": 0.0,
				"gross": 0.0,
				"deduction": 0.0,
				"net": 0.0,
			},
		)
		bucket["employees"] += 1
		slip_earnings = earn_map.get(slip.name, {})
		categorized = 0.0
		for field, comp_names in COMPONENTS.items():
			amt = sum(slip_earnings.get(comp, 0.0) for comp in comp_names)
			bucket[field] += amt
			categorized += amt
		gross = flt(slip.gross_pay)
		bucket["lain_lain"] += flt(gross - categorized, 2)
		bucket["gross"] += gross
		bucket["deduction"] += flt(slip.total_deduction)
		bucket["net"] += flt(slip.net_pay)

	rows = []
	for department in sorted(group):
		rows.append(dict(group[department], department=department, currency="IDR"))

	total = {
		"employees": 0,
		"basic": 0.0,
		"tunjangan": 0.0,
		"lembur": 0.0,
		"lain_lain": 0.0,
		"gross": 0.0,
		"deduction": 0.0,
		"net": 0.0,
	}
	for row in rows:
		for field in total:
			total[field] += row[field]
	rows.append(dict(total, department=_("Total"), currency="IDR"))

	return columns, rows, None, None, []
