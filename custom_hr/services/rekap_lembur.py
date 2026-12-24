# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Shared engine for Rekap Lembur Outlet (sheet LEMBUR OKTOBER) and Rekap Lembur PH (sheet OVERTIME INDIVIDU)."""

from __future__ import annotations

import io
import json
from datetime import date, timedelta

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from custom_hr.api.overtime import _sees_all, _their_outlets
from custom_hr.api.overtime_pay import hours_to_hmm, overtime_multiplier
from custom_hr.services.payroll_access import (
	ROLE_PAYROLL_OUTLET,
	ROLE_PAYROLL_PH,
	SCOPE_OUTLET,
	SCOPE_PH,
	require_company_payroll_scope,
	require_employee_payroll_scope,
	user_payroll_scope,
)

MAX_RANGE_DAYS = 62

GROUP_OUTLET = "Outlet"
GROUP_PH = "PH (Non-Outlet)"

SOURCE_PAID = "Dibayar (Disetujui & Aktual)"
SOURCE_PLANNED = "Disetujui (Jam Rencana)"
SOURCE_ACTUAL = "Aktual Attendance"

MONTH_SHORT_ID = ("", "Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")
MONTH_LONG_ID = (
	"",
	"JANUARI",
	"FEBRUARI",
	"MARET",
	"APRIL",
	"MEI",
	"JUNI",
	"JULI",
	"AGUSTUS",
	"SEPTEMBER",
	"OKTOBER",
	"NOVEMBER",
	"DESEMBER",
)

OUTLET_REPORT_ROLES = {
	"System Manager",
	"HR Manager",
	"HR User",
	ROLE_PAYROLL_OUTLET,
	"Outlet Leader",
	"SPV Outlet",
	"Overtime Approver",
}

PH_REPORT_ROLES = {
	"System Manager",
	"HR Manager",
	"HR User",
	ROLE_PAYROLL_PH,
	"Overtime Approver",
}


def default_cutoff_bounds(today=None) -> tuple[date, date]:
	"""Default payroll cutoff period (26th previous month .. 25th current month)."""
	ref = getdate(today)
	if ref.day >= 26:
		start = date(ref.year, ref.month, 26)
		next_month = (start.replace(day=1) + timedelta(days=32)).replace(day=1)
		end = date(next_month.year, next_month.month, 25)
	else:
		end = date(ref.year, ref.month, 25)
		prev_month_last = end.replace(day=1) - timedelta(days=1)
		start = date(prev_month_last.year, prev_month_last.month, 26)
	return start, end


def _date_fieldname(day: date) -> str:
	return f"d_{day.strftime('%Y_%m_%d')}"


def _date_list(from_date: date, to_date: date) -> list[date]:
	if from_date > to_date:
		frappe.throw(_("Dari Tanggal tidak boleh lebih besar dari Sampai Tanggal."))
	span = (to_date - from_date).days + 1
	if span > MAX_RANGE_DAYS:
		frappe.throw(
			_("Rentang tanggal maksimal {0} hari agar tabel laporan dan export Excel tetap ringan.").format(
				MAX_RANGE_DAYS
			)
		)
	return [add_days(from_date, i) for i in range(span)]


def _require_report_access(kelompok: str, user: str | None = None) -> None:
	user = user or frappe.session.user
	if user == "Administrator":
		return
	allowed = OUTLET_REPORT_ROLES if kelompok == GROUP_OUTLET else PH_REPORT_ROLES
	if not (allowed & set(frappe.get_roles(user))):
		label = "Rekap Lembur Outlet" if kelompok == GROUP_OUTLET else "Rekap Lembur PH"
		frappe.throw(_("Anda tidak memiliki izin membuka laporan {0}.").format(label), frappe.PermissionError)

	scope = user_payroll_scope(user)
	if kelompok == GROUP_OUTLET and scope == SCOPE_PH:
		frappe.throw(
			_("Akses ditolak: peran Payroll PH tidak dapat membuka Rekap Lembur Outlet."),
			frappe.PermissionError,
		)
	if kelompok == GROUP_PH and scope == SCOPE_OUTLET:
		frappe.throw(
			_("Akses ditolak: peran Payroll Outlet tidak dapat membuka Rekap Lembur PH."),
			frappe.PermissionError,
		)


def _normalize_filters(filters, kelompok: str) -> frappe._dict:
	if kelompok not in (GROUP_OUTLET, GROUP_PH):
		frappe.throw(_("Kelompok laporan lembur tidak valid."))
	if isinstance(filters, str):
		filters = json.loads(filters) if filters.strip() else {}
	f = frappe._dict(filters or {})
	default_from, default_to = default_cutoff_bounds()
	f.from_date = getdate(f.get("from_date") or default_from)
	f.to_date = getdate(f.get("to_date") or default_to)
	f.kelompok = kelompok
	f.sumber_jam = (f.get("sumber_jam") or SOURCE_PAID).strip()
	if f.sumber_jam not in (SOURCE_PAID, SOURCE_PLANNED, SOURCE_ACTUAL):
		f.sumber_jam = SOURCE_PAID
	f.tampilkan_tanpa_lembur = cint(f.get("tampilkan_tanpa_lembur"))

	if kelompok == GROUP_PH:
		f.outlet = None
	else:
		f.department = None

	scope = user_payroll_scope()
	if scope in (SCOPE_PH, SCOPE_OUTLET):
		if f.get("company"):
			require_company_payroll_scope(f.company)
		if f.get("employee"):
			require_employee_payroll_scope(f.employee)
	return f


def _is_privileged_viewer(user: str) -> bool:
	if _sees_all(user):
		return True
	return user_payroll_scope(user) in (SCOPE_PH, SCOPE_OUTLET)


def _overtime_type_cache(type_names: set[str]) -> dict[str, frappe._dict]:
	if not type_names:
		return {}
	rows = frappe.get_all(
		"Overtime Type",
		filters={"name": ["in", sorted(type_names)]},
		fields=[
			"name",
			"overtime_calculation_method",
			"hourly_rate",
			"overtime_salary_component",
			"applicable_for_weekend",
			"applicable_for_public_holiday",
			"standard_multiplier",
			"weekend_multiplier",
			"public_holiday_multiplier",
		],
		ignore_permissions=True,
	)
	return {r.name: r for r in rows}


def _is_holiday_overtime(overtime_type_name: str | None, ot_map: dict[str, frappe._dict]) -> bool:
	ot = ot_map.get(overtime_type_name or "")
	if ot and (ot.get("overtime_salary_component") or "").strip() == "Lembur Holiday":
		return True
	low = (overtime_type_name or "").lower()
	return "holiday" in low or "libur" in low


def _employee_holiday_map(employees: list[str], from_date: date, to_date: date) -> dict[str, dict[date, frappe._dict]]:
	"""Batch-load {employee: {date: holiday_row}} to match overtime_pay_by_component multipliers without N+1 queries."""
	if not employees:
		return {}
	emp_rows = frappe.get_all(
		"Employee",
		filters={"name": ["in", employees]},
		fields=["name", "holiday_list", "company"],
		ignore_permissions=True,
	)
	companies = {r.company for r in emp_rows if r.company}
	company_hl = (
		dict(
			frappe.get_all(
				"Company",
				filters={"name": ["in", list(companies)]},
				fields=["name", "default_holiday_list"],
				as_list=True,
				ignore_permissions=True,
			)
		)
		if companies
		else {}
	)
	emp_to_hl = {r.name: (r.holiday_list or company_hl.get(r.company) or "") for r in emp_rows}
	hl_names = sorted({hl for hl in emp_to_hl.values() if hl})
	if not hl_names:
		return {}
	hl_entries = frappe.get_all(
		"Holiday",
		filters={"parent": ["in", hl_names], "holiday_date": ["between", [from_date, to_date]]},
		fields=["parent", "holiday_date", "weekly_off"],
		ignore_permissions=True,
	)
	by_hl: dict[str, dict[date, frappe._dict]] = {}
	for h in hl_entries:
		by_hl.setdefault(h.parent, {})[getdate(h.holiday_date)] = h
	return {emp: by_hl.get(hl, {}) for emp, hl in emp_to_hl.items() if hl in by_hl}


def _employee_scope_conditions(filters: frappe._dict, user: str, params: dict) -> list[str]:
	conds = ["COALESCE(emp.outlet, '') != ''" if filters.kelompok == GROUP_OUTLET else "COALESCE(emp.outlet, '') = ''"]

	if filters.get("company"):
		conds.append("emp.company = %(company)s")
		params["company"] = filters.company
	if filters.get("outlet"):
		conds.append("emp.outlet = %(outlet)s")
		params["outlet"] = filters.outlet
	if filters.get("department"):
		conds.append("emp.department = %(department)s")
		params["department"] = filters.department
	if filters.get("employee"):
		conds.append("emp.name = %(employee)s")
		params["employee"] = filters.employee

	if not _is_privileged_viewer(user):
		if filters.kelompok == GROUP_OUTLET:
			outlets = _their_outlets(user)
			if outlets:
				conds.append("emp.outlet IN %(viewer_outlets)s")
				params["viewer_outlets"] = tuple(outlets)
			else:
				conds.append("1=0")
		else:
			conds.append("1=0")
	return conds


def _fetch_overtime_entries(filters: frappe._dict, user: str) -> tuple[dict[tuple[str, date], frappe._dict], dict[str, frappe._dict]]:
	"""Fetch approved overtime records in range, respecting Outlet/PH separation & non-HR approver scope."""
	params = {"from_date": filters.from_date, "to_date": filters.to_date}
	conds = [
		"otr.docstatus != 2",
		"otr.status NOT IN ('Ditolak', 'Dibatalkan')",
		"COALESCE(NULLIF(otre.approval_state, ''), otr.status) = 'Disetujui'",
		"otr.date BETWEEN %(from_date)s AND %(to_date)s",
		"COALESCE(emp.outlet, '') != ''" if filters.kelompok == GROUP_OUTLET else "COALESCE(emp.outlet, '') = ''",
	]

	if filters.get("company"):
		conds.append("COALESCE(NULLIF(emp.company, ''), otr.company) = %(company)s")
		params["company"] = filters.company
	if filters.get("outlet"):
		conds.append("COALESCE(NULLIF(emp.outlet, ''), otr.outlet) = %(outlet)s")
		params["outlet"] = filters.outlet
	if filters.get("department"):
		conds.append("emp.department = %(department)s")
		params["department"] = filters.department
	if filters.get("employee"):
		conds.append("otre.employee = %(employee)s")
		params["employee"] = filters.employee

	if not _is_privileged_viewer(user):
		params["viewer_user"] = user
		named = "(otr.approver_1 = %(viewer_user)s OR otr.approver_2 = %(viewer_user)s OR (otr.owner = %(viewer_user)s AND COALESCE(otr.outlet, '') = ''))"
		outlets = _their_outlets(user)
		if outlets and filters.kelompok == GROUP_OUTLET:
			params["viewer_outlets"] = tuple(outlets)
			conds.append(f"(otr.outlet IN %(viewer_outlets)s OR {named})")
		else:
			conds.append(named)

	rows = frappe.db.sql(
		f"""
		SELECT
			otr.name AS request,
			otr.date AS ot_date,
			otr.planned_hours,
			otr.overtime_type,
			otr.outlet AS request_outlet,
			otre.employee,
			COALESCE(NULLIF(emp.employee_name, ''), otre.employee_name, otre.employee) AS employee_name,
			emp.outlet AS emp_outlet,
			emp.department,
			emp.designation,
			emp.company
		FROM `tabOvertime Request` otr
		INNER JOIN `tabOvertime Request Employee` otre ON otre.parent = otr.name
		LEFT JOIN `tabEmployee` emp ON emp.name = otre.employee
		WHERE {" AND ".join(conds)}
		""",
		params,
		as_dict=True,
	)

	planned: dict[tuple[str, date], frappe._dict] = {}
	employees_info: dict[str, frappe._dict] = {}
	for r in rows:
		day = getdate(r.ot_date)
		key = (r.employee, day)
		cap = flt(r.planned_hours)
		if key not in planned or cap < planned[key].planned_hours:
			planned[key] = frappe._dict(
				request=r.request,
				planned_hours=cap,
				overtime_type=r.overtime_type,
			)
		if r.employee not in employees_info:
			employees_info[r.employee] = frappe._dict(
				employee=r.employee,
				employee_name=r.employee_name,
				outlet=r.emp_outlet or r.request_outlet or "",
				department=r.department or "",
				designation=r.designation or "",
				company=r.company or "",
			)

	if not planned:
		return {}, employees_info

	actual_map: dict[tuple[str, date], float] = {}
	if filters.sumber_jam in (SOURCE_PAID, SOURCE_ACTUAL):
		att_rows = frappe.get_all(
			"Attendance",
			filters={
				"employee": ["in", sorted({e for e, _ in planned})],
				"attendance_date": ["between", [filters.from_date, filters.to_date]],
				"docstatus": 1,
			},
			fields=["employee", "attendance_date", "actual_overtime_duration"],
			ignore_permissions=True,
		)
		actual_map = {
			(a.employee, getdate(a.attendance_date)): flt(a.actual_overtime_duration)
			for a in att_rows
		}

	resolved: dict[tuple[str, date], frappe._dict] = {}
	for key, item in planned.items():
		if filters.sumber_jam == SOURCE_PLANNED:
			hours = item.planned_hours
		elif filters.sumber_jam == SOURCE_ACTUAL:
			hours = actual_map.get(key, 0.0)
		else:
			hours = min(actual_map.get(key, 0.0), item.planned_hours)
		if hours > 0:
			resolved[key] = frappe._dict(
				hours=flt(hours, 2),
				overtime_type=item.overtime_type,
			)
	return resolved, employees_info


def _fetch_zero_overtime_employees(filters: frappe._dict, user: str, existing: dict[str, frappe._dict]) -> dict[str, frappe._dict]:
	"""Add active employees with 0 overtime when `tampilkan_tanpa_lembur` is checked (matching Excel full roster)."""
	params = {"from_date": filters.from_date}
	conds = ["(emp.status = 'Active' OR emp.relieving_date >= %(from_date)s)"]
	conds.extend(_employee_scope_conditions(filters, user, params))
	rows = frappe.db.sql(
		f"""
		SELECT emp.name AS employee, emp.employee_name, emp.outlet, emp.department, emp.designation, emp.company
		FROM `tabEmployee` emp
		WHERE {" AND ".join(conds)}
		""",
		params,
		as_dict=True,
	)
	merged = dict(existing)
	for r in rows:
		merged.setdefault(
			r.employee,
			frappe._dict(
				employee=r.employee,
				employee_name=r.employee_name or r.employee,
				outlet=r.outlet or "",
				department=r.department or "",
				designation=r.designation or "",
				company=r.company or "",
			),
		)
	return merged


def _build_columns(dates: list[date], kelompok: str) -> list[dict]:
	cols: list[dict] = [{"fieldname": "no", "label": _("No"), "fieldtype": "Int", "width": 50}]

	if kelompok == GROUP_OUTLET:
		cols.extend(
			[
				{"fieldname": "penempatan", "label": _("Penempatan"), "fieldtype": "Data", "width": 220},
				{"fieldname": "employee_name", "label": _("Crew"), "fieldtype": "Data", "width": 190},
			]
		)
	else:
		cols.extend(
			[
				{"fieldname": "employee_name", "label": _("Nama"), "fieldtype": "Data", "width": 200},
				{"fieldname": "designation", "label": _("Jabatan"), "fieldtype": "Data", "width": 170},
			]
		)

	for day in dates:
		cols.append(
			{
				"fieldname": _date_fieldname(day),
				"label": f"{day.day} {MONTH_SHORT_ID[day.month]}",
				"fieldtype": "Float",
				"precision": 2,
				"width": 62,
				"is_date_col": 1,
			}
		)

	cols.append({"fieldname": "total_hours", "label": _("Total"), "fieldtype": "Float", "precision": 2, "width": 82})

	if kelompok == GROUP_OUTLET:
		cols.append(
			{
				"fieldname": "upah_total",
				"label": _("Upah Lembur"),
				"fieldtype": "Currency",
				"options": "currency",
				"width": 130,
			}
		)
	else:
		cols.extend(
			[
				{"fieldname": "reguler_hours", "label": _("Reguler"), "fieldtype": "Float", "precision": 2, "width": 82},
				{"fieldname": "holiday_hours", "label": _("Holiday"), "fieldtype": "Float", "precision": 2, "width": 82},
				{
					"fieldname": "upah_reguler",
					"label": _("Upah Reguler"),
					"fieldtype": "Currency",
					"options": "currency",
					"width": 125,
				},
				{
					"fieldname": "upah_holiday",
					"label": _("Upah Holiday"),
					"fieldtype": "Currency",
					"options": "currency",
					"width": 125,
				},
				{
					"fieldname": "upah_total",
					"label": _("Total Upah"),
					"fieldtype": "Currency",
					"options": "currency",
					"width": 130,
				},
			]
		)
	return cols


def build_report_payload(filters=None, *, kelompok: str, user: str | None = None) -> frappe._dict:
	"""Shared builder used by both Script Reports and Excel export."""
	user = user or frappe.session.user
	_require_report_access(kelompok, user)
	f = _normalize_filters(filters, kelompok)
	dates = _date_list(f.from_date, f.to_date)
	columns = _build_columns(dates, kelompok)

	entries, emp_info = _fetch_overtime_entries(f, user)
	if f.tampilkan_tanpa_lembur:
		emp_info = _fetch_zero_overtime_employees(f, user, emp_info)
	else:
		active_emps = {emp for emp, _ in entries}
		emp_info = {emp: info for emp, info in emp_info.items() if emp in active_emps}

	if not emp_info:
		return frappe._dict(
			filters=f,
			dates=dates,
			columns=columns,
			rows=[],
			total_row=None,
			summary=[],
		)

	ot_types = _overtime_type_cache({row.overtime_type for row in entries.values() if row.overtime_type})
	emp_holidays = _employee_holiday_map(list(emp_info), f.from_date, f.to_date)

	per_emp: dict[str, dict[date, frappe._dict]] = {}
	for (emp, day), item in entries.items():
		per_emp.setdefault(emp, {})[day] = item

	def _sort_key(info: frappe._dict):
		name = (info.employee_name or info.employee or "").lower()
		if kelompok == GROUP_PH:
			return (name, info.employee or "")
		return ((info.outlet or "").lower(), name, info.employee or "")

	ordered_emps = sorted(emp_info.values(), key=_sort_key)

	rows: list[dict] = []
	date_totals = {day: 0.0 for day in dates}
	grand_total_hours = 0.0
	grand_reguler_hours = 0.0
	grand_holiday_hours = 0.0
	grand_upah_reguler = 0.0
	grand_upah_holiday = 0.0
	grand_upah_total = 0.0
	employees_with_ot = 0

	for idx, info in enumerate(ordered_emps, start=1):
		emp_days = per_emp.get(info.employee, {})
		hl_for_emp = emp_holidays.get(info.employee, {})
		row = {
			"no": idx,
			"employee": info.employee,
			"penempatan": info.outlet or info.department or "",
			"employee_name": info.employee_name,
			"designation": info.designation,
			"currency": "IDR",
		}

		emp_total = 0.0
		emp_reguler = 0.0
		emp_holiday = 0.0
		upah_reguler = 0.0
		upah_holiday = 0.0
		upah_other = 0.0

		for day in dates:
			fname = _date_fieldname(day)
			item = emp_days.get(day)
			if not item:
				row[fname] = None
				continue

			hrs = flt(item.hours, 2)
			row[fname] = hrs
			emp_total += hrs
			date_totals[day] += hrs

			is_hol = _is_holiday_overtime(item.overtime_type, ot_types)
			if is_hol:
				emp_holiday += hrs
			else:
				emp_reguler += hrs

			ot_doc = ot_types.get(item.overtime_type or "")
			if ot_doc and ot_doc.overtime_calculation_method == "Fixed Hourly Rate" and flt(ot_doc.hourly_rate) > 0:
				# Mirror Salary Slip's overtime_pay_by_component (H.MM x hourly_rate x day multiplier).
				amt = hours_to_hmm(hrs) * flt(ot_doc.hourly_rate) * overtime_multiplier(ot_doc, hl_for_emp.get(day))
				comp = (ot_doc.overtime_salary_component or "").strip()
				if comp == "Lembur Holiday" or is_hol:
					upah_holiday += amt
				elif comp == "Lembur Reguler" or not is_hol:
					upah_reguler += amt
				else:
					upah_other += amt

		if emp_total > 0:
			employees_with_ot += 1

		row["total_hours"] = flt(emp_total, 2)
		row["reguler_hours"] = flt(emp_reguler, 2)
		row["holiday_hours"] = flt(emp_holiday, 2)
		row["upah_reguler"] = flt(upah_reguler, 2)
		row["upah_holiday"] = flt(upah_holiday, 2)
		row["upah_total"] = flt(upah_reguler + upah_holiday + upah_other, 2)
		rows.append(row)

		grand_total_hours += emp_total
		grand_reguler_hours += emp_reguler
		grand_holiday_hours += emp_holiday
		grand_upah_reguler += row["upah_reguler"]
		grand_upah_holiday += row["upah_holiday"]
		grand_upah_total += row["upah_total"]

	total_row = {
		"no": None,
		"employee": "",
		"penempatan": "",
		"employee_name": _("TOTAL"),
		"designation": "",
		"currency": "IDR",
		"is_total_row": 1,
		"total_hours": flt(grand_total_hours, 2),
		"reguler_hours": flt(grand_reguler_hours, 2),
		"holiday_hours": flt(grand_holiday_hours, 2),
		"upah_reguler": flt(grand_upah_reguler, 2),
		"upah_holiday": flt(grand_upah_holiday, 2),
		"upah_total": flt(grand_upah_total, 2),
	}
	for day in dates:
		val = flt(date_totals[day], 2)
		total_row[_date_fieldname(day)] = val if val > 0 else None

	summary = [
		{"label": _("Karyawan Lembur"), "value": employees_with_ot, "datatype": "Int", "indicator": "Blue"},
		{"label": _("Total Jam Lembur"), "value": flt(grand_total_hours, 2), "datatype": "Float", "indicator": "Orange"},
	]
	if kelompok == GROUP_PH:
		summary.extend(
			[
				{"label": _("Jam Reguler"), "value": flt(grand_reguler_hours, 2), "datatype": "Float", "indicator": "Green"},
				{"label": _("Jam Holiday"), "value": flt(grand_holiday_hours, 2), "datatype": "Float", "indicator": "Blue"},
			]
		)
	summary.append(
		{
			"label": _("Total Upah Lembur"),
			"value": flt(grand_upah_total, 2),
			"datatype": "Currency",
			"currency": "IDR",
			"indicator": "Green",
		}
	)

	return frappe._dict(
		filters=f,
		dates=dates,
		columns=columns,
		rows=rows,
		total_row=total_row,
		summary=summary,
	)


def execute_rekap_lembur(filters, kelompok: str):
	payload = build_report_payload(filters, kelompok=kelompok)
	data = list(payload.rows)
	if payload.total_row:
		data.append(payload.total_row)
	return payload.columns, data, None, None, payload.summary


def _format_id_date(day: date) -> str:
	return f"{day.day} {MONTH_LONG_ID[day.month].title()} {day.year}"


def build_excel_workbook(payload: frappe._dict) -> Workbook:
	"""Generate an .xlsx workbook mirroring HRD's LEMBUR OKTOBER (Outlet) or OVERTIME INDIVIDU (PH) sheet."""
	wb = Workbook()
	ws = wb.active
	f = payload.filters
	dates: list[date] = payload.dates
	rows: list[dict] = payload.rows

	if f.kelompok == GROUP_OUTLET:
		ws.title = "LEMBUR OUTLET"
		title_text = "LEMBUR OUTLET"
		left_cols = [
			("no", "NO", 5),
			("penempatan", "PENEMPATAN", 34),
			("employee_name", "CREW", 28),
		]
		right_cols = [
			("total_hours", "TOTAL", 10, "hours"),
			("upah_total", "UPAH LEMBUR", 15, "currency"),
		]
	else:
		ws.title = "OVERTIME INDIVIDU"
		title_text = "OVERTIME INDIVIDU (PH)"
		left_cols = [
			("no", "NO", 5),
			("employee_name", "NAMA", 28),
			("designation", "JABATAN", 24),
		]
		right_cols = [
			("total_hours", "TOTAL", 10, "hours"),
			("reguler_hours", "REGULER", 10, "hours"),
			("holiday_hours", "HOLIDAY", 10, "hours"),
			("upah_reguler", "UPAH REGULER", 15, "currency"),
			("upah_holiday", "UPAH HOLIDAY", 15, "currency"),
			("upah_total", "TOTAL UPAH", 15, "currency"),
		]

	thin_side = Side(style="thin", color="CBD5E1")
	med_top = Side(style="medium", color="334155")
	cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
	total_border = Border(left=thin_side, right=thin_side, top=med_top, bottom=med_top)

	fill_month = PatternFill("solid", fgColor="DBEAFE")
	fill_header = PatternFill("solid", fgColor="E2E8F0")
	fill_total_hdr = PatternFill("solid", fgColor="FF9900")
	fill_total_col = PatternFill("solid", fgColor="FFF2CC")
	fill_grand_total = PatternFill("solid", fgColor="F1F5F9")

	font_title = Font(bold=True, size=13)
	font_subtitle = Font(italic=True, size=10, color="334155")
	font_hdr = Font(bold=True, size=10, color="0F172A")
	font_bold = Font(bold=True, size=10)
	font_body = Font(size=10)

	align_center = Alignment(horizontal="center", vertical="center")
	align_left = Alignment(horizontal="left", vertical="center")
	align_right = Alignment(horizontal="right", vertical="center")

	ws["B1"] = title_text
	ws["B1"].font = font_title
	period_parts = [f"Periode: {_format_id_date(f.from_date)} sd {_format_id_date(f.to_date)}"]
	if f.get("outlet"):
		period_parts.append(f"Outlet: {f.outlet}")
	if f.get("department"):
		period_parts.append(f"Departemen: {f.department}")
	if f.get("company"):
		period_parts.append(f"Company: {f.company}")
	if f.sumber_jam != SOURCE_PAID:
		period_parts.append(f"Sumber: {f.sumber_jam}")
	ws["B2"] = " | ".join(period_parts)
	ws["B2"].font = font_subtitle

	date_start_col = len(left_cols) + 1
	date_end_col = date_start_col + len(dates) - 1
	right_start_col = date_end_col + 1

	# Row 3: Merged month group headers across dates (e.g. SEPTEMBER | OKTOBER)
	if dates:
		month_runs: list[tuple[int, int, str]] = []
		run_start = 0
		for i in range(1, len(dates) + 1):
			if i == len(dates) or (dates[i].year, dates[i].month) != (dates[run_start].year, dates[run_start].month):
				label = MONTH_LONG_ID[dates[run_start].month]
				if dates[0].year != dates[-1].year:
					label = f"{label} {dates[run_start].year}"
				month_runs.append((date_start_col + run_start, date_start_col + i - 1, label))
				run_start = i
		for c_start, c_end, label in month_runs:
			if c_end > c_start:
				ws.merge_cells(start_row=3, start_column=c_start, end_row=3, end_column=c_end)
			for c in range(c_start, c_end + 1):
				cell = ws.cell(row=3, column=c)
				cell.fill = fill_month
				cell.border = cell_border
			top_cell = ws.cell(row=3, column=c_start, value=label)
			top_cell.font = font_hdr
			top_cell.alignment = align_center

	right_end_col = right_start_col + len(right_cols) - 1
	if right_end_col > right_start_col:
		ws.merge_cells(start_row=3, start_column=right_start_col, end_row=3, end_column=right_end_col)
	for c in range(right_start_col, right_end_col + 1):
		cell = ws.cell(row=3, column=c)
		cell.fill = fill_header
		cell.border = cell_border
	acc_hdr = ws.cell(row=3, column=right_start_col, value="AKUMULASI LEMBUR")
	acc_hdr.font = font_hdr
	acc_hdr.alignment = align_center

	# Row 4: Column headers
	for offset, (_field, label, width) in enumerate(left_cols):
		col_idx = offset + 1
		c = ws.cell(row=4, column=col_idx, value=label)
		c.font = font_hdr
		c.fill = fill_header
		c.alignment = align_center if offset == 0 else align_left
		c.border = cell_border
		ws.column_dimensions[get_column_letter(col_idx)].width = width

	for offset, day in enumerate(dates):
		col_idx = date_start_col + offset
		c = ws.cell(row=4, column=col_idx, value=day.day)
		c.font = font_hdr
		c.fill = fill_header
		c.alignment = align_center
		c.border = cell_border
		ws.column_dimensions[get_column_letter(col_idx)].width = 5.5

	for offset, (field, label, width, _kind) in enumerate(right_cols):
		col_idx = right_start_col + offset
		c = ws.cell(row=4, column=col_idx, value=label)
		c.font = font_hdr
		c.fill = fill_total_hdr if field == "total_hours" else fill_header
		c.alignment = align_center
		c.border = cell_border
		ws.column_dimensions[get_column_letter(col_idx)].width = width

	ws.row_dimensions[3].height = 20
	ws.row_dimensions[4].height = 22
	ws.freeze_panes = f"{get_column_letter(date_start_col)}5"

	date_start_letter = get_column_letter(date_start_col)
	date_end_letter = get_column_letter(date_end_col)

	for row_offset, row in enumerate(rows):
		r_idx = 5 + row_offset

		for offset, (field, _label, _width) in enumerate(left_cols):
			col_idx = offset + 1
			c = ws.cell(row=r_idx, column=col_idx, value=row.get(field))
			c.font = font_body
			c.alignment = align_center if offset == 0 else align_left
			c.border = cell_border

		for offset, day in enumerate(dates):
			col_idx = date_start_col + offset
			val = row.get(_date_fieldname(day))
			c = ws.cell(row=r_idx, column=col_idx, value=val)
			c.font = font_body
			c.alignment = align_center
			c.border = cell_border
			if val is not None:
				c.number_format = "0.##"

		for offset, (field, _label, _width, kind) in enumerate(right_cols):
			col_idx = right_start_col + offset
			if field == "total_hours" and dates:
				val = f"=SUM({date_start_letter}{r_idx}:{date_end_letter}{r_idx})"
			else:
				val = row.get(field) or 0
			c = ws.cell(row=r_idx, column=col_idx, value=val)
			c.font = font_bold if field in ("total_hours", "upah_total") else font_body
			c.border = cell_border
			if field == "total_hours":
				c.fill = fill_total_col
			if kind == "currency":
				c.alignment = align_right
				c.number_format = "#,##0"
			else:
				c.alignment = align_center
				c.number_format = "0.##"

	if rows:
		total_r = 5 + len(rows)
		label_col = min(2, len(left_cols))
		for col_idx in range(1, len(left_cols) + 1):
			c = ws.cell(row=total_r, column=col_idx, value="TOTAL" if col_idx == label_col else None)
			c.font = font_bold
			c.fill = fill_grand_total
			c.alignment = align_left if col_idx == label_col else align_center
			c.border = total_border

		for offset in range(len(dates)):
			col_idx = date_start_col + offset
			letter = get_column_letter(col_idx)
			c = ws.cell(row=total_r, column=col_idx, value=f"=SUM({letter}5:{letter}{total_r - 1})")
			c.font = font_bold
			c.fill = fill_grand_total
			c.alignment = align_center
			c.number_format = "0.##"
			c.border = total_border

		for offset, (field, _label, _width, kind) in enumerate(right_cols):
			col_idx = right_start_col + offset
			letter = get_column_letter(col_idx)
			c = ws.cell(row=total_r, column=col_idx, value=f"=SUM({letter}5:{letter}{total_r - 1})")
			c.font = font_bold
			c.fill = fill_total_hdr if field == "total_hours" else fill_grand_total
			c.border = total_border
			if kind == "currency":
				c.alignment = align_right
				c.number_format = "#,##0"
			else:
				c.alignment = align_center
				c.number_format = "0.##"

	return wb


@frappe.whitelist(methods=["GET"])
def export_rekap_lembur_excel(
	kelompok=None,
	from_date=None,
	to_date=None,
	company=None,
	outlet=None,
	department=None,
	employee=None,
	sumber_jam=None,
	tampilkan_tanpa_lembur=0,
):
	"""Download styled Excel (.xlsx) workbook for Rekap Lembur Outlet or Rekap Lembur PH."""
	payload = build_report_payload(
		{
			"from_date": from_date,
			"to_date": to_date,
			"company": company,
			"outlet": outlet,
			"department": department,
			"employee": employee,
			"sumber_jam": sumber_jam,
			"tampilkan_tanpa_lembur": tampilkan_tanpa_lembur,
		},
		kelompok=kelompok,
	)
	wb = build_excel_workbook(payload)
	f = payload.filters
	suffix = "Outlet" if f.kelompok == GROUP_OUTLET else "PH"
	buf = io.BytesIO()
	wb.save(buf)
	frappe.local.response.filename = f"Rekap_Lembur_{suffix}_{f.from_date}_{f.to_date}.xlsx"
	frappe.local.response.filecontent = buf.getvalue()
	frappe.local.response.type = "binary"
