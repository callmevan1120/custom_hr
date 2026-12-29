"""Bulk Deduct from Salary for paid Employee Advances with 'Repay Unclaimed Amount from Salary'."""

import json
from datetime import date

import frappe
from frappe import _
from frappe.utils import add_months, flt, getdate
from hrms.hr.doctype.employee_advance.employee_advance import create_return_through_additional_salary

from custom_hr.api.payroll_input import CUTOFF_DAY
from custom_hr.services.payroll_access import employee_matches_payroll_scope, require_employee_payroll_scope


def _require() -> None:
	if not (frappe.has_permission("Employee Advance", "read") and frappe.has_permission("Additional Salary", "submit")):
		frappe.throw(_("Not permitted"), frappe.PermissionError)


def _default_payroll_date(today: date | None = None) -> date:
	"""Current payroll cutoff date (25th of this month, or next month after the 25th)."""
	ref = getdate(today) if today else getdate()
	base = ref.replace(day=1)
	if ref.day > CUTOFF_DAY:
		base = getdate(add_months(base, 1))
	return base.replace(day=CUTOFF_DAY)


def _scheduled_returns(advance_names: list[str]) -> dict[str, float]:
	"""Submitted Additional Salary amounts linked to each Employee Advance not yet posted into return_amount."""
	if not advance_names:
		return {}
	rows = frappe.db.sql(
		"""
		SELECT add_sal.ref_docname, COALESCE(SUM(add_sal.amount), 0) AS amount
		FROM `tabAdditional Salary` add_sal
		WHERE add_sal.docstatus = 1
			AND add_sal.ref_doctype = 'Employee Advance'
			AND add_sal.ref_docname IN %(names)s
			AND NOT EXISTS (
				SELECT 1
				FROM `tabSalary Detail` sd
				INNER JOIN `tabSalary Slip` ss ON ss.name = sd.parent
				WHERE sd.parenttype = 'Salary Slip'
					AND sd.additional_salary = add_sal.name
					AND ss.docstatus = 1
					AND COALESCE(ss.journal_entry, '') != ''
			)
		GROUP BY add_sal.ref_docname
		""",
		{"names": tuple(advance_names)},
		as_dict=True,
	)
	return {row.ref_docname: flt(row.amount, 2) for row in rows}


def _remaining_balance(adv, scheduled_amount: float) -> float:
	return flt(
		flt(adv.get("paid_amount"))
		- flt(adv.get("claimed_amount"))
		- flt(adv.get("return_amount"))
		- flt(scheduled_amount),
		2,
	)


def eligible_advances(rows: list | None = None, scheduled: dict[str, float] | None = None) -> list[dict]:
	"""Return paid Employee Advances still having an unscheduled return balance."""
	if rows is None:
		rows = frappe.get_all(
			"Employee Advance",
			filters={
				"docstatus": 1,
				"repay_unclaimed_amount_from_salary": 1,
				"status": ["in", ["Paid", "Partly Claimed and Returned"]],
			},
			fields=[
				"name",
				"employee",
				"employee_name",
				"company",
				"currency",
				"posting_date",
				"advance_account",
				"paid_amount",
				"claimed_amount",
				"return_amount",
			],
			order_by="company asc, posting_date asc, employee_name asc",
		)
	if scheduled is None:
		scheduled = _scheduled_returns([row.name for row in rows])

	eligible = []
	for row in rows:
		if not employee_matches_payroll_scope(row.employee, company=row.get("company")):
			continue
		sched = flt(scheduled.get(row.name), 2)
		remaining = _remaining_balance(row, sched)
		if remaining <= 0:
			continue
		eligible.append(
			{
				"name": row.name,
				"employee": row.employee,
				"employee_name": row.employee_name,
				"company": row.company,
				"currency": row.currency,
				"posting_date": str(row.posting_date),
				"advance_account": row.get("advance_account"),
				"paid_amount": flt(row.paid_amount, 2),
				"claimed_amount": flt(row.claimed_amount, 2),
				"return_amount": flt(row.get("return_amount"), 2),
				"scheduled_amount": sched,
				"remaining_amount": remaining,
			}
		)
	return eligible


def _recalculate_draft_slips(employees: set[str], payroll_date: date) -> int:
	"""Re-save draft Salary Slips covering payroll_date so newly submitted Additional Salaries apply immediately."""
	if not employees:
		return 0
	slips = frappe.get_all(
		"Salary Slip",
		filters={
			"docstatus": 0,
			"employee": ["in", sorted(employees)],
			"start_date": ["<=", payroll_date],
			"end_date": [">=", payroll_date],
		},
		pluck="name",
	)
	for name in slips:
		frappe.get_doc("Salary Slip", name).save()
	return len(slips)


def _active_deduction(component: str | None) -> str | None:
	if not component:
		return None
	info = frappe.db.get_value("Salary Component", component, ["name", "type", "disabled"], as_dict=True)
	return info.name if info and info.type == "Deduction" and not info.disabled else None


def _default_deduct_component(advances: list[dict]) -> str | None:
	"""Resolve default Deduction component from prior advance returns or Payroll Settings account mapping."""
	last_used = frappe.get_all(
		"Additional Salary",
		filters={"docstatus": 1, "ref_doctype": "Employee Advance"},
		pluck="salary_component",
		order_by="creation desc",
		limit=1,
	)
	if last_used:
		comp = _active_deduction(last_used[0])
		if comp:
			return comp

	accounts = {row.get("advance_account") for row in advances if row.get("advance_account")}
	numbers = {
		frappe.db.get_value("Account", acct, "account_number")
		for acct in accounts
	} - {None, ""}
	if numbers:
		settings = frappe.get_cached_doc("Payroll Settings")
		for row in settings.get("component_accounts") or ():
			if (row.account_number or "").strip() in numbers:
				comp = _active_deduction(row.salary_component)
				if comp:
					return comp
	return None


@frappe.whitelist(methods=["GET"])
def get_deduct_targets() -> dict:
	_require()
	advances = eligible_advances()
	return {
		"advances": advances,
		"default_component": _default_deduct_component(advances),
		"default_payroll_date": str(_default_payroll_date()),
	}


def _lock_employee_advance(adv_name: str) -> None:
	"""Serialize concurrent bulk deductions on the same Employee Advance row."""
	frappe.db.sql("SELECT name FROM `tabEmployee Advance` WHERE name = %s FOR UPDATE", (adv_name,))


def _submitted_slip_for_date(employee: str, payroll_date: date) -> str | None:
	"""Return submitted Salary Slip covering payroll_date, if any (blocks scheduling into closed cutoffs)."""
	rows = frappe.db.sql(
		"""
		SELECT name FROM `tabSalary Slip`
		WHERE docstatus = 1 AND employee = %s AND start_date <= %s AND end_date >= %s
		LIMIT 1
		""",
		(employee, payroll_date, payroll_date),
	)
	return rows[0][0] if rows else None


@frappe.whitelist(methods=["POST"])
def bulk_deduct_from_salary(advances: str | list, salary_component: str, payroll_date: str) -> dict:
	"""Create & submit native Additional Salary return entries for each selected Employee Advance."""
	_require()
	names = json.loads(advances) if isinstance(advances, str) else list(advances or [])
	names = list(dict.fromkeys(str(n) for n in names if n))
	if not names:
		frappe.throw(_("Pilih minimal satu Employee Advance."))

	comp = frappe.db.get_value("Salary Component", salary_component, ["name", "type", "disabled"], as_dict=True)
	if not comp or comp.disabled or comp.type != "Deduction":
		frappe.throw(_("Komponen gaji {0} harus aktif dan bertipe Deduction.").format(salary_component or "''"))
	target_date = getdate(payroll_date)

	created, errors, affected_employees = [], [], set()
	for idx, adv_name in enumerate(names):
		sp = f"ea_bulk_{idx}"
		frappe.db.savepoint(sp)
		try:
			_lock_employee_advance(adv_name)
			adv = frappe.get_doc("Employee Advance", adv_name)
			require_employee_payroll_scope(adv.employee, company=adv.company)
			if adv.docstatus != 1 or not adv.repay_unclaimed_amount_from_salary:
				frappe.throw(_("{0} belum berstatus Paid dengan Repay Unclaimed Amount from Salary.").format(adv_name))
			if closed_slip := _submitted_slip_for_date(adv.employee, target_date):
				frappe.throw(
					_("Slip gaji {0} untuk tanggal {1} sudah disubmit ({2}). Pilih tanggal payroll periode berikutnya.").format(
						adv.employee_name or adv.employee, target_date, closed_slip
					)
				)
			fresh_scheduled = flt(_scheduled_returns([adv_name]).get(adv_name))
			remaining = _remaining_balance(adv, fresh_scheduled)
			if remaining <= 0:
				frappe.throw(_("{0} sudah tidak memiliki sisa yang belum dijadwalkan.").format(adv_name))

			add_sal = create_return_through_additional_salary(adv)
			add_sal.salary_component = comp.name
			add_sal.payroll_date = target_date
			add_sal.amount = remaining
			add_sal.insert()
			add_sal.submit()
			affected_employees.add(adv.employee)
			created.append(
				{
					"name": adv_name,
					"additional_salary": add_sal.name,
					"employee_name": adv.employee_name,
					"amount": flt(add_sal.amount, 2),
				}
			)
		except Exception as exc:
			frappe.db.rollback(save_point=sp)
			errors.append({"name": adv_name, "error": str(exc)})

	recalculated = _recalculate_draft_slips(affected_employees, target_date)
	return {"created": created, "recalculated": recalculated, "errors": errors}
