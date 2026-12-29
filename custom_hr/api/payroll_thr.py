"""THR calculation, preview, bulk Additional Salary generation, and Excel export."""

import io
import json
import math
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import flt, getdate
from frappe.utils.nestedset import get_ancestors_of
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from custom_hr.api import require_page_access
from custom_hr.api.payroll_input import (
	LATEST_SSA_SQL,
	_additional_salaries,
	_lock_employees,
	_paid_employees,
	_recalculate_draft_slips,
	period_bounds,
	plan_cell,
)
from custom_hr.api.payroll_match import nip_text
from custom_hr.services.payroll_access import employee_scope_sql, require_employee_payroll_scope
from custom_hr.services.payroll_penalties import daily_rate_for

PAGE = "payroll-thr"
THR_COMPONENT = "THR"
ROUNDING_MODES = {"auto", "ceiling", "exact"}


def _daily_rate_map(employees: list[dict], settings) -> dict[str, dict]:
	dept_cache = {}
	rates = {}
	rows = settings.daily_rates or []
	for row in employees:
		dept = row.get("department")
		if dept and dept not in dept_cache:
			dept_cache[dept] = [dept, *get_ancestors_of("Department", dept)]
		departments = dept_cache.get(dept, [])
		rates[row["employee"]] = daily_rate_for(rows, row.get("company"), departments)
	return rates


def calculate_thr_row(
	row: dict,
	*,
	cutoff_date,
	daily_rates: dict | None = None,
	designation_allowances: dict | None = None,
	rounding_mode: str = "auto",
	min_months: float = 1.0,
	ph_work_days: int = 21,
	outlet_work_days: int = 26,
) -> frappe._dict:
	"""Pure THR calculation for one employee row matching HR's PH and Outlet rules."""
	mode = (rounding_mode or "auto").strip().lower()
	if mode not in ROUNDING_MODES:
		frappe.throw(_("Mode pembulatan masa kerja tidak valid."))

	ss_name = (row.get("salary_structure") or "").strip()
	is_harian_outlet = ss_name == "Gaji Harian Outlet"
	is_outlet = is_harian_outlet or ss_name == "Gaji Outlet" or (bool(row.get("outlet")) and ss_name != "Gaji PH")

	daily = daily_rates or {}
	desig_row = (designation_allowances or {}).get(row.get("designation") or "", {})
	tunjangan_jabatan = flt(desig_row.get("tunjangan_jabatan"))
	tunjangan_resiko = 0.0 if is_outlet else flt(desig_row.get("tunjangan_resiko"))

	if is_harian_outlet:
		category = "Harian Outlet"
		gaji_pokok = flt(row.get("base")) * int(outlet_work_days)
		uang_makan = 0.0
		transport = 0.0
	elif is_outlet:
		category = "Outlet"
		gaji_pokok = flt(row.get("base"))
		uang_makan = flt(daily.get("uang_makan")) * int(outlet_work_days)
		transport = 0.0
	else:
		category = "PH"
		gaji_pokok = flt(row.get("base"))
		uang_makan = flt(daily.get("uang_makan")) * int(ph_work_days)
		transport = flt(daily.get("transport")) * int(ph_work_days)

	base_thp = float(round(gaji_pokok + uang_makan + transport + tunjangan_jabatan + tunjangan_resiko))
	cutoff = getdate(cutoff_date)
	doj = row.get("date_of_joining")

	missing_doj = False
	eligible = False
	tenure_months = 0.0
	suggested_thr = 0.0

	if not doj:
		missing_doj = True
		status_note = _("Tanggal masuk kosong")
	else:
		doj_date = getdate(doj)
		if doj_date > cutoff:
			status_note = _("Masuk setelah patokan")
		else:
			days = (cutoff - doj_date).days
			raw_months = days / 30.0
			use_ceiling = (mode == "ceiling") or (mode == "auto" and is_outlet)
			if use_ceiling and raw_months > 0:
				tenure_months = float(math.ceil(raw_months))
			else:
				tenure_months = round(raw_months, 2)

			min_m = max(flt(min_months), 0.0)
			if tenure_months < min_m:
				status_note = _("Masa kerja < {0} bln").format(f"{min_m:g}")
			elif tenure_months >= 12:
				eligible = True
				suggested_thr = float(round(base_thp))
				status_note = _("Penuh (>= 12 bln)")
			else:
				eligible = True
				suggested_thr = float(round((tenure_months / 12.0) * base_thp))
				status_note = _("Prorata ({0}/12)").format(f"{tenure_months:g}")

	return frappe._dict(
		employee=row.get("employee"),
		employee_name=row.get("employee_name"),
		nip=nip_text(row.get("nip")),
		company=row.get("company"),
		department=row.get("department"),
		outlet=row.get("outlet"),
		designation=row.get("designation"),
		salary_structure=ss_name,
		category=category,
		date_of_joining=str(doj) if doj else None,
		tenure_months=tenure_months,
		gaji_pokok=round(gaji_pokok),
		uang_makan=round(uang_makan),
		transport=round(transport),
		tunjangan_jabatan=round(tunjangan_jabatan),
		tunjangan_resiko=round(tunjangan_resiko),
		base_thp=base_thp,
		suggested_thr=suggested_thr,
		eligible=eligible,
		missing_doj=missing_doj,
		status_note=status_note,
	)


def _period_employees(start, end, company=None, search=None) -> list[dict]:
	conditions = [
		"ssa.docstatus = 1",
		"ssa.from_date <= %(end)s",
		LATEST_SSA_SQL,
		"(emp.status = 'Active' OR emp.relieving_date >= %(start)s)",
	]
	params = {"start": start, "end": end}
	if company:
		conditions.append("ssa.company = %(company)s")
		params["company"] = company
	if search:
		conditions.append("(emp.employee_name LIKE %(search)s OR emp.name LIKE %(search)s OR emp.employee_number LIKE %(search)s)")
		params["search"] = f"%{search}%"
	if scope_cond := employee_scope_sql("emp"):
		conditions.append(scope_cond)

	rows = frappe.db.sql(
		f"""
		SELECT emp.name AS employee, emp.employee_name, emp.employee_number AS nip,
			emp.department, emp.outlet, emp.designation, emp.date_of_joining,
			ssa.company, ssa.salary_structure, ssa.base, ssa.from_date, ssa.creation
		FROM `tabSalary Structure Assignment` ssa
		JOIN `tabEmployee` emp ON emp.name = ssa.employee
		WHERE {" AND ".join(conditions)}
		ORDER BY ssa.from_date DESC, ssa.creation DESC
		""",
		params,
		as_dict=True,
	)
	latest_by_emp = {}
	for row in rows:
		latest_by_emp.setdefault(row.employee, row)
	return sorted(latest_by_emp.values(), key=lambda r: (r.company or "", r.employee_name or ""))


def _build_thr_preview(
	*,
	month: str,
	cutoff_date: str | None = None,
	company: str | None = None,
	search: str | None = None,
	rounding_mode: str = "auto",
	min_months: float = 1.0,
	ph_work_days: int = 21,
	outlet_work_days: int = 26,
) -> dict:
	start, end = period_bounds(month)
	cutoff = getdate(cutoff_date) if cutoff_date else end
	ph_days = max(int(flt(ph_work_days) or 21), 1)
	outlet_days = max(int(flt(outlet_work_days) or 26), 1)

	employees = _period_employees(start, end, company=company, search=search)
	names = [r["employee"] for r in employees]
	settings = frappe.get_cached_doc("Payroll Settings")
	by_desig = {row.designation: row for row in (settings.designation_allowances or []) if row.designation}
	rates = _daily_rate_map(employees, settings)
	cells = _additional_salaries(names, [THR_COMPONENT], start, end)
	paid = _paid_employees(names, start, end)

	result_rows = []
	total_suggested = 0.0
	total_saved = 0.0
	eligible_count = 0
	missing_doj_count = 0

	for emp_row in employees:
		calc = calculate_thr_row(
			emp_row,
			cutoff_date=cutoff,
			daily_rates=rates.get(emp_row["employee"]),
			designation_allowances=by_desig,
			rounding_mode=rounding_mode,
			min_months=min_months,
			ph_work_days=ph_days,
			outlet_work_days=outlet_days,
		)
		entries = cells.get((calc.employee, THR_COMPONENT), [])
		saved_amount = sum(flt(entry.amount) for entry in entries)
		calc.saved_thr = saved_amount
		calc.multiple = len(entries) > 1
		calc.locked = calc.employee in paid
		calc.amount = saved_amount if entries else calc.suggested_thr

		total_suggested += calc.suggested_thr
		total_saved += saved_amount
		if calc.eligible:
			eligible_count += 1
		if calc.missing_doj:
			missing_doj_count += 1
		result_rows.append(calc)

	return {
		"start": str(start),
		"end": str(end),
		"cutoff_date": str(cutoff),
		"component_exists": bool(frappe.db.exists("Salary Component", THR_COMPONENT)),
		"employees": len(result_rows),
		"eligible": eligible_count,
		"missing_doj": missing_doj_count,
		"total_suggested": total_suggested,
		"total_saved": total_saved,
		"rows": result_rows,
	}


@frappe.whitelist(methods=["GET"])
def get_thr_preview(
	month: str,
	cutoff_date: str | None = None,
	company: str | None = None,
	search: str | None = None,
	rounding_mode: str = "auto",
	min_months: float = 1.0,
	ph_work_days: int = 21,
	outlet_work_days: int = 26,
) -> dict:
	require_page_access(PAGE)
	return _build_thr_preview(
		month=month,
		cutoff_date=cutoff_date,
		company=company,
		search=search,
		rounding_mode=rounding_mode,
		min_months=min_months,
		ph_work_days=ph_work_days,
		outlet_work_days=outlet_work_days,
	)


@frappe.whitelist(methods=["POST"])
def save_thr(month: str, changes: str | list) -> dict:
	"""Create, update, or cancel THR Additional Salary records for the selected period."""
	require_page_access(PAGE)
	if not frappe.has_permission("Additional Salary", "submit"):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	if not frappe.db.exists("Salary Component", THR_COMPONENT):
		frappe.throw(_("Salary Component {0} belum tersedia. Jalankan migrate atau buat komponen terlebih dahulu.").format(THR_COMPONENT))

	changes = json.loads(changes) if isinstance(changes, str) else (changes or [])
	start, end = period_bounds(month)
	seen_employees = set()
	for change in changes:
		employee = change.get("employee")
		if employee:
			if employee in seen_employees:
				frappe.throw(_("Perubahan duplikat THR untuk {0} dalam satu penyimpanan.").format(employee))
			seen_employees.add(employee)
	employees = sorted(seen_employees)
	if not employees:
		return {"create": 0, "replace": 0, "cancel": 0, "keep": 0}

	_lock_employees(employees)
	cells = _additional_salaries(employees, [THR_COMPONENT], start, end)
	paid = _paid_employees(employees, start, end)
	companies = dict(frappe.get_all("Employee", filters={"name": ["in", employees]}, fields=["name", "company"], as_list=True))
	result = defaultdict(int)
	touched_employees, cancelled = set(), set()

	for change in changes:
		employee = change.get("employee")
		require_employee_payroll_scope(employee, company=companies.get(employee))
		amount = flt(change.get("amount"))
		if amount < 0:
			frappe.throw(_("Nilai THR untuk {0} tidak boleh minus.").format(employee))
		if employee in paid:
			frappe.throw(_("Slip gaji {0} periode ini sudah disubmit.").format(employee))
		existing = cells.get((employee, THR_COMPONENT), [])
		action = plan_cell([entry.amount for entry in existing], amount)
		if action == "locked":
			frappe.throw(_("{0} punya lebih dari satu Additional Salary THR di periode ini. Rapikan dari daftar Additional Salary.").format(employee))
		if action in ("cancel", "replace"):
			frappe.get_doc("Additional Salary", existing[0].name).cancel()
			cancelled.add(existing[0].name)
		if action in ("create", "replace"):
			frappe.get_doc(
				{
					"doctype": "Additional Salary",
					"employee": employee,
					"company": companies[employee],
					"salary_component": THR_COMPONENT,
					"amount": amount,
					"payroll_date": end,
					"overwrite_salary_structure_amount": 0,
				}
			).submit()
		if action != "keep":
			touched_employees.add(employee)
		result[action] += 1
	if touched_employees:
		result["recalculated"] = _recalculate_draft_slips(touched_employees, start, end, cancelled)
	return dict(result)


@frappe.whitelist(methods=["GET"])
def export_thr_excel(
	month: str,
	cutoff_date: str | None = None,
	company: str | None = None,
	search: str | None = None,
	rounding_mode: str = "auto",
	min_months: float = 1.0,
	ph_work_days: int = 21,
	outlet_work_days: int = 26,
):
	"""Download Simulasi THR workbook for Finance/HR review."""
	require_page_access(PAGE)
	data = _build_thr_preview(
		month=month,
		cutoff_date=cutoff_date,
		company=company,
		search=search,
		rounding_mode=rounding_mode,
		min_months=min_months,
		ph_work_days=ph_work_days,
		outlet_work_days=outlet_work_days,
	)

	wb = Workbook()
	ws = wb.active
	ws.title = "Simulasi THR"

	ws["A1"] = f"Simulasi THR — Periode {month} (Patokan: {data['cutoff_date']})"
	ws["A1"].font = Font(bold=True, size=12)

	headers = [
		"No", "NIP", "Nama Karyawan", "Company", "Kategori", "Outlet / Department",
		"Jabatan", "Tgl Masuk", "Masa Kerja (Bln)", "Gaji Pokok", "Uang Makan",
		"Transport", "Tunj. Jabatan", "Resiko", "Dasar THP", "Saran THR", "THR Tersimpan", "Keterangan",
	]
	fill = PatternFill("solid", fgColor="E2E8F0")
	for col_idx, header in enumerate(headers, start=1):
		cell = ws.cell(row=3, column=col_idx, value=header)
		cell.font = Font(bold=True)
		cell.fill = fill
		cell.alignment = Alignment(horizontal="center" if col_idx in (1, 8, 9) else "left")

	money_cols = set(range(10, 18))
	for idx, row in enumerate(data["rows"], start=1):
		r_idx = idx + 3
		place = row.outlet or row.department or ""
		values = [
			idx, row.nip or "", row.employee_name or row.employee, row.company or "", row.category,
			place, row.designation or "", row.date_of_joining or "", row.tenure_months,
			row.gaji_pokok, row.uang_makan, row.transport, row.tunjangan_jabatan,
			row.tunjangan_resiko, row.base_thp, row.suggested_thr, row.saved_thr, row.status_note,
		]
		for col_idx, val in enumerate(values, start=1):
			c = ws.cell(row=r_idx, column=col_idx, value=val)
			if col_idx in money_cols:
				c.number_format = "#,##0"

	widths = [6, 12, 28, 28, 14, 28, 20, 13, 15, 14, 14, 14, 14, 14, 15, 15, 15, 22]
	for col_idx, width in enumerate(widths, start=1):
		ws.column_dimensions[ws.cell(row=3, column=col_idx).column_letter].width = width

	buf = io.BytesIO()
	wb.save(buf)
	frappe.local.response.filename = f"Simulasi_THR_{month}.xlsx"
	frappe.local.response.filecontent = buf.getvalue()
	frappe.local.response.type = "binary"
