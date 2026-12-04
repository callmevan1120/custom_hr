"""Leave Type auto allocation: a fresh submitted Leave Allocation per active (outlet / non-outlet) employee every period.

Each allocation covers exactly one period, so unused leave expires with it (e.g. Izin Sakit 2x per month,
or Cuti Tahunan 12x per year anchored to either a fixed day of the month or each employee's Date of Joining).
"""

from datetime import date, timedelta

import frappe
from frappe import _
from frappe.utils import add_months, cint, flt, getdate

PERIOD_MONTHS = {"Monthly": 1, "Quarterly": 3, "Yearly": 12}
PERIOD_BASED_ON = ("Fixed Day", "Date of Joining")
# Outlet employees are the ones with Employee.outlet set.
APPLIES_TO = {"All Employees": {}, "Outlet": {"outlet": ["is", "set"]}, "Non-Outlet": {"outlet": ["is", "not set"]}}


def period_for(day, every: str, start_day: int) -> tuple[date, date]:
	"""The shared calendar period containing `day`; periods start on `start_day` and are aligned to January."""
	day, months = getdate(day), PERIOD_MONTHS[every]
	index = day.year * 12 + day.month - 1 - (day.day < start_day)  # before the start day = previous month's period
	index -= index % months
	start = date(index // 12, index % 12 + 1, start_day)
	return start, add_months(start, months) - timedelta(days=1)


def period_for_joining(day, every: str, date_of_joining) -> tuple[date, date] | None:
	"""The employee-specific period containing `day`, anchored to `date_of_joining`."""
	if not date_of_joining:
		return None
	day, doj, months = getdate(day), getdate(date_of_joining), PERIOD_MONTHS[every]
	if day < doj:
		return None
	k = ((day.year - doj.year) * 12 + (day.month - doj.month)) // months
	start = add_months(doj, k * months)
	while start > day and k > 0:
		k -= 1
		start = add_months(doj, k * months)
	while add_months(doj, (k + 1) * months) <= day:
		k += 1
		start = add_months(doj, k * months)
	return start, add_months(doj, (k + 1) * months) - timedelta(days=1)


def eligible_from_date(date_of_joining, applicable_after: int) -> date | None:
	"""First date an employee meets Leave Type.applicable_after (calendar days from Date of Joining).

	Multiples of 365 days align to at least the full year anniversary so leap years do not
	trigger a 1-day allocation right before the employee's first anniversary.
	"""
	if not date_of_joining:
		return None
	doj = getdate(date_of_joining)
	days = cint(applicable_after)
	if days <= 0:
		return doj
	eligible = doj + timedelta(days=days)
	if days % 365 == 0:
		eligible = max(eligible, add_months(doj, 12 * (days // 365)))
	return eligible


def employee_period(day, row, employee, fixed_period: tuple[date, date] | None = None) -> tuple[date, date] | None:
	"""Return (from_date, to_date) for one employee on `day`, or None if ineligible or relieved."""
	today = getdate(day)
	doj = getdate(employee.date_of_joining) if employee.get("date_of_joining") else None
	if not doj:
		return None

	based_on = row.get("auto_allocate_based_on") or "Fixed Day"
	applicable_after = cint(row.get("applicable_after"))

	if applicable_after > 0:
		eligible_from = eligible_from_date(doj, applicable_after)
		if not eligible_from or today < eligible_from:
			return None
	else:
		eligible_from = None

	if based_on == "Date of Joining":
		period = period_for_joining(today, row.auto_allocate_every, doj)
		if not period:
			return None
		from_date, to_date = period
	else:
		from_date, to_date = fixed_period or period_for(today, row.auto_allocate_every, cint(row.auto_allocate_start_day) or 1)
		if doj > to_date:
			return None

	if eligible_from and eligible_from > from_date:
		from_date = eligible_from
	if from_date > to_date:
		return None

	relieving_date = getdate(employee.relieving_date) if employee.get("relieving_date") else None
	if relieving_date and relieving_date < from_date:
		return None

	return from_date, to_date


def validate_leave_type(doc, method=None):
	"""Leave Type validate: auto allocation needs a positive amount, a period, a basis and (for Fixed Day) a start day."""
	if not doc.get("auto_allocate"):
		return
	if doc.is_lwp:
		frappe.throw(_("Leave Without Pay cannot be allocated automatically."))
	if flt(doc.auto_allocate_leaves) <= 0:
		frappe.throw(_("Leaves per Period must be more than 0."))
	if doc.auto_allocate_every not in PERIOD_MONTHS:
		frappe.throw(_("Choose an Allocation Period."))
	if (doc.get("auto_allocate_for") or "All Employees") not in APPLIES_TO:
		frappe.throw(_("Choose who the allocation Applies To."))
	based_on = doc.get("auto_allocate_based_on") or "Fixed Day"
	if based_on not in PERIOD_BASED_ON:
		frappe.throw(_("Choose what the allocation period is Based On."))
	if based_on == "Fixed Day" and not 1 <= cint(doc.auto_allocate_start_day) <= 28:
		frappe.throw(_("Period Starts On Day must be between 1 and 28."))


def on_leave_type_update(doc, method=None):
	"""Give everyone the current period right away instead of waiting for the daily job."""
	if doc.get("auto_allocate"):
		frappe.enqueue(allocate, queue="long", leave_type=doc.name, enqueue_after_commit=True)


def allocate(today=None, leave_type=None):
	"""Daily job: create the current period's allocation for every active eligible employee who has none yet."""
	ref_day = getdate(today) if today else getdate()
	filters = {"auto_allocate": 1, **({"name": leave_type} if leave_type else {})}
	created = []
	for row in frappe.get_all(
		"Leave Type",
		filters=filters,
		fields=[
			"name",
			"auto_allocate_every",
			"auto_allocate_leaves",
			"auto_allocate_start_day",
			"auto_allocate_for",
			"auto_allocate_based_on",
			"applicable_after",
		],
	):
		based_on = row.get("auto_allocate_based_on") or "Fixed Day"
		fixed_period = period_for(ref_day, row.auto_allocate_every, cint(row.auto_allocate_start_day) or 1) if based_on == "Fixed Day" else None
		employees = frappe.get_all(
			"Employee",
			filters={"status": "Active", **APPLIES_TO.get(row.auto_allocate_for or "All Employees", {})},
			fields=["name", "date_of_joining", "relieving_date"],
		)
		candidates = []
		for emp in employees:
			period = employee_period(ref_day, row, emp, fixed_period=fixed_period)
			if period:
				candidates.append((emp.name, period[0], period[1]))

		if not candidates:
			continue

		min_from = min(from_date for _, from_date, _ in candidates)
		max_to = max(to_date for _, _, to_date in candidates)
		existing_by_employee: dict[str, list[tuple[date, date]]] = {}
		for alloc in frappe.get_all(
			"Leave Allocation",
			filters={"leave_type": row.name, "docstatus": 1, "from_date": ["<=", max_to], "to_date": [">=", min_from]},
			fields=["employee", "from_date", "to_date"],
		):
			existing_by_employee.setdefault(alloc.employee, []).append((getdate(alloc.from_date), getdate(alloc.to_date)))

		for employee, from_date, to_date in candidates:
			if any(a_from <= to_date and a_to >= from_date for a_from, a_to in existing_by_employee.get(employee, ())):
				continue
			frappe.db.savepoint("leave_auto_allocation")
			try:
				frappe.get_doc({
					"doctype": "Leave Allocation",
					"employee": employee,
					"leave_type": row.name,
					"from_date": from_date,
					"to_date": to_date,
					"new_leaves_allocated": flt(row.auto_allocate_leaves),
				}).insert(ignore_permissions=True).submit()
				created.append((employee, row.name))
			except Exception:
				# One employee's bad data must not stop everyone else's allocation.
				frappe.db.rollback(save_point="leave_auto_allocation")
				frappe.log_error(title=f"Leave auto allocation failed: {employee} / {row.name}")
	return created
