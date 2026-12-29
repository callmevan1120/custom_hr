"""Payroll period input: one grid for the monthly Additional Salary amounts HR decides per employee.

Rows are employees with a Salary Structure Assignment, columns are the Salary Components ticked
"Tampil di Input Additional Salary". Saving only creates or cancels native Additional Salary.
"""

import json
from collections import defaultdict
from datetime import date

import frappe
from frappe import _
from frappe.utils import add_months, flt, getdate

from custom_hr.api import require_page_access
from custom_hr.services.payroll_access import (
	company_scope_sql,
	employee_scope_sql,
	require_employee_payroll_scope,
)
from custom_hr.services.payroll_penalties import HALF_DAY_FULL_HOURS

PAGE = "payroll-period-input"
CUTOFF_DAY = 25  # outlet period runs from the 26th of the previous month to the 25th

# Restricts an `ssa` alias to each employee's single latest submitted SSA effective on or before %(end)s.
LATEST_SSA_SQL = """
	NOT EXISTS (
		SELECT 1
		FROM `tabSalary Structure Assignment` newer
		WHERE newer.employee = ssa.employee
			AND newer.docstatus = 1
			AND newer.from_date <= %(end)s
			AND (
				newer.from_date > ssa.from_date
				OR (newer.from_date = ssa.from_date AND newer.creation > ssa.creation)
				OR (newer.from_date = ssa.from_date AND newer.creation = ssa.creation AND newer.name > ssa.name)
			)
	)
"""


def period_bounds(month: str) -> tuple[date, date]:
	"""'2026-10' -> 26 Sep 2026 .. 25 Oct 2026."""
	try:
		year, mon = (int(part) for part in str(month).split("-")[:2])
		end = date(year, mon, CUTOFF_DAY)
	except ValueError:
		frappe.throw(_("Periode harus berformat YYYY-MM."))
	return getdate(add_months(end, -1)).replace(day=CUTOFF_DAY + 1), end


def plan_cell(existing: list[float], amount: float | None) -> str:
	"""What saving one cell does: keep, create, replace, cancel, or refuse when it holds several entries."""
	if len(existing) > 1:
		return "locked"
	current = existing[0] if existing else None
	if not amount:
		return "cancel" if current else "keep"
	if current is None:
		return "create"
	return "keep" if flt(current) == flt(amount) else "replace"


def _components() -> list[dict]:
	return frappe.get_all(
		"Salary Component",
		filters={"show_in_period_input": 1, "disabled": 0},
		fields=["name", "salary_component_abbr as abbr", "type"],
		order_by="type desc, name asc",  # earnings first, then deductions
	)


def _employees(start, end, company=None, search=None) -> list[dict]:
	params = {"start": start, "end": end}
	conditions = [
		"ssa.docstatus = 1",
		"ssa.from_date <= %(end)s",
		LATEST_SSA_SQL,
		"(emp.status = 'Active' OR emp.relieving_date >= %(start)s)",
	]
	if company:
		conditions.append("ssa.company = %(company)s")
		params["company"] = company
	if search:
		conditions.append("(emp.employee_name LIKE %(search)s OR emp.name LIKE %(search)s)")
		params["search"] = f"%{search}%"
	if emp_cond := employee_scope_sql("emp"):
		conditions.append(emp_cond)
	if co_cond := company_scope_sql("ssa.company"):
		conditions.append(co_cond)
	return frappe.db.sql(
		f"""
		SELECT emp.name AS employee, emp.employee_name, ssa.company
		FROM `tabSalary Structure Assignment` ssa
		INNER JOIN `tabEmployee` emp ON emp.name = ssa.employee
		WHERE {' AND '.join(conditions)}
		ORDER BY ssa.company, emp.employee_name
		""",
		params,
		as_dict=True,
	)


def _additional_salaries(employees, components, start, end) -> dict:
	cells = defaultdict(list)
	if not employees or not components:
		return cells
	for row in frappe.get_all(
		"Additional Salary",
		filters={
			"docstatus": 1,
			"is_recurring": 0,
			"employee": ["in", employees],
			"salary_component": ["in", components],
			"payroll_date": ["between", [start, end]],
		},
		fields=["name", "employee", "salary_component", "amount"],
	):
		cells[(row.employee, row.salary_component)].append(row)
	return cells


def _paid_employees(employees, start, end) -> set:
	"""A submitted slip for the period fixes its Additional Salary: those rows are read-only."""
	if not employees:
		return set()
	return set(
		frappe.get_all(
			"Salary Slip",
			filters={"docstatus": 1, "employee": ["in", employees], "start_date": ["<=", end], "end_date": [">=", start]},
			pluck="employee",
		)
	)


def _attendance(employees, start, end) -> dict:
	if not employees:
		return {}
	rows = frappe.db.sql(
		"""
		SELECT att.employee,
			SUM(
				CASE
					WHEN att.status IN ('Present', 'Work From Home') THEN 1
					WHEN att.status = 'On Leave' AND IFNULL(lt.dihitung_hadir, 0) = 1 THEN 1
					WHEN att.status = 'Half Day'
						AND IFNULL(att.missing_checkout, 0) = 0
						AND IFNULL(att.half_day_status, '') != 'Absent'
						THEN LEAST(1, GREATEST(0, IFNULL(att.working_hours, 0)) / %(half_day_hours)s)
					ELSE 0
				END
			) AS hadir,
			SUM(att.late_entry) AS telat, SUM(att.early_exit) AS pulang_cepat, SUM(att.missing_checkout) AS tidak_out
		FROM `tabAttendance` att
		LEFT JOIN `tabLeave Type` lt ON lt.name = att.leave_type
		WHERE att.docstatus = 1 AND att.employee IN %(employees)s AND att.attendance_date BETWEEN %(start)s AND %(end)s
		GROUP BY att.employee
		""",
		{"employees": tuple(employees), "start": start, "end": end, "half_day_hours": HALF_DAY_FULL_HOURS},
		as_dict=True,
	)
	for row in rows:
		row.hadir = flt(row.hadir, 5)
	return {row.employee: row for row in rows}


def _recalculate_draft_slips(employees: set[str], start: date, end: date, cancelled: set[str]) -> int:
	"""Re-save draft Salary Slips overlapping the period so period input edits apply immediately."""
	if not employees:
		return 0
	slips = frappe.get_all(
		"Salary Slip",
		filters={
			"docstatus": 0,
			"employee": ["in", sorted(employees)],
			"start_date": ["<=", end],
			"end_date": [">=", start],
		},
		pluck="name",
	)
	for name in slips:
		slip = frappe.get_doc("Salary Slip", name)
		if cancelled:
			for table in ("earnings", "deductions"):
				slip.set(table, [row for row in slip.get(table) if row.additional_salary not in cancelled])
		slip.save()
	return len(slips)


@frappe.whitelist(methods=["GET"])
def get_period_input(month: str, company: str | None = None, search: str | None = None) -> dict:
	require_page_access(PAGE)
	start, end = period_bounds(month)
	components = _components()
	employees = _employees(start, end, company, search)
	names = [row.employee for row in employees]
	cells = _additional_salaries(names, [c.name for c in components], start, end)
	paid = _paid_employees(names, start, end)
	attendance = _attendance(names, start, end)
	for row in employees:
		row.locked = row.employee in paid
		row.attendance = attendance.get(row.employee) or {}
		row.amounts = {}
		for component in components:
			entries = cells.get((row.employee, component.name), [])
			row.amounts[component.name] = {
				"amount": sum(flt(entry.amount) for entry in entries),
				"multiple": len(entries) > 1,
			}
	return {"start": start, "end": end, "components": components, "rows": employees}


def _lock_employees(employees: list[str]) -> None:
	"""Serialize concurrent Additional Salary mutations per Employee in deterministic order."""
	names = sorted({emp for emp in employees if emp})
	if not names:
		return
	placeholders = ", ".join(["%s"] * len(names))
	frappe.db.sql(
		f"SELECT name FROM `tabEmployee` WHERE name IN ({placeholders}) ORDER BY name FOR UPDATE",
		tuple(names),
	)


@frappe.whitelist(methods=["POST"])
def save_period_input(month: str, changes: str | list) -> dict:
	"""Each change is {employee, component, amount}. All or nothing: any refusal rolls the request back."""
	require_page_access(PAGE)
	changes = json.loads(changes) if isinstance(changes, str) else (changes or [])
	start, end = period_bounds(month)
	allowed = {c.name for c in _components()}
	seen_keys = set()
	for change in changes:
		key = (change.get("employee"), change.get("component"))
		if key in seen_keys:
			frappe.throw(_("Perubahan duplikat untuk {0} ({1}) dalam satu penyimpanan.").format(key[0], key[1]))
		seen_keys.add(key)
	employees = sorted({change["employee"] for change in changes if change.get("employee")})
	if not employees:
		return {}
	_lock_employees(employees)
	cells = _additional_salaries(employees, list(allowed), start, end)
	paid = _paid_employees(employees, start, end)
	companies = dict(frappe.get_all("Employee", filters={"name": ["in", employees]}, fields=["name", "company"], as_list=True))
	result = defaultdict(int)
	touched_employees, cancelled = set(), set()

	for change in changes:
		employee, component = change["employee"], change["component"]
		require_employee_payroll_scope(employee, company=companies.get(employee))
		amount = flt(change.get("amount"))
		if component not in allowed:
			frappe.throw(_("Komponen {0} tidak tampil di Input Additional Salary.").format(component))
		if amount < 0:
			frappe.throw(_("Nilai {0} untuk {1} tidak boleh minus.").format(component, employee))
		if employee in paid:
			frappe.throw(_("Slip gaji {0} periode ini sudah disubmit.").format(employee))
		existing = cells.get((employee, component), [])
		action = plan_cell([entry.amount for entry in existing], amount)
		if action == "locked":
			frappe.throw(_("{0} punya lebih dari satu Additional Salary {1} di periode ini. Rapikan dari daftar Additional Salary.").format(employee, component))
		if action in ("cancel", "replace"):
			frappe.get_doc("Additional Salary", existing[0].name).cancel()
			cancelled.add(existing[0].name)
		if action in ("create", "replace"):
			frappe.get_doc(
				{
					"doctype": "Additional Salary",
					"employee": employee,
					"company": companies[employee],
					"salary_component": component,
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
