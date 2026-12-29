# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Attendance marking for off-shift / unscheduled-day check-ins (e.g. Saturday/Sunday overtime or departments without shifts).

Native HRMS only auto-marks Attendance for check-ins attached to a Shift Type.
When an employee punches IN and OUT without a shift (and not on an Outlet session),
this service creates a Present Attendance with all worked hours recorded in
`actual_overtime_duration`. Payable overtime (`paid_overtime_hours`) is still
governed strictly by approved Overtime Requests via `attendance_overtime.py`.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, getdate

from custom_hr.api.roster import HR_ROLES
from custom_hr.services.attendance_overtime import stamp_employee_date


def _offshift_day_logs(employee: str, work_date, *, for_update: bool = False) -> list[dict]:
	day = getdate(work_date)
	start = datetime.combine(day, time.min)
	end = start + timedelta(days=1)
	log = frappe.qb.DocType("Employee Checkin")
	query = (
		frappe.qb.from_(log)
		.select(
			log.name,
			log.employee,
			log.log_type,
			log.time,
			log.shift,
			log.offshift,
			log.attendance,
			log.attendance_source,
			log.skip_auto_attendance,
		)
		.where(
			(log.employee == employee)
			& (log.time >= start)
			& (log.time < end)
			& (log.skip_auto_attendance == 0)
			& (log.attendance.isnull() | (log.attendance == ""))
			& (log.shift.isnull() | (log.shift == ""))
			& (log.attendance_source.isnull() | (log.attendance_source != "Outlet"))
		)
		.orderby(log.time, log.name)
	)
	if for_update:
		query = query.for_update()
	return query.run(as_dict=True)


def _link_logs(logs: list[dict], attendance_name: str) -> None:
	for row in logs:
		frappe.db.set_value("Employee Checkin", row.name, "attendance", attendance_name, update_modified=False)


def _skip_logs(logs: list[dict]) -> None:
	for row in logs:
		frappe.db.set_value("Employee Checkin", row.name, "skip_auto_attendance", 1, update_modified=False)


def _process_day_locked(employee: str, work_date) -> dict:
	day = getdate(work_date)
	emp = frappe.db.get_value(
		"Employee",
		employee,
		["name", "company", "department", "outlet", "status"],
		as_dict=True,
		for_update=True,
	)
	if not emp or not emp.company:
		return {"status": "skipped", "reason": "employee_not_found"}

	logs = _offshift_day_logs(employee, day, for_update=True)
	if not logs:
		return {"status": "skipped", "reason": "no_unlinked_logs"}

	ins = [row for row in logs if row.log_type == "IN"]
	outs = [row for row in logs if row.log_type == "OUT"]
	if not ins or not outs:
		return {"status": "skipped", "reason": "incomplete_pair"}

	first_in = ins[0]
	last_out = outs[-1]
	in_time = get_datetime(first_in.time)
	out_time = get_datetime(last_out.time)
	if out_time < in_time:
		return {"status": "skipped", "reason": "out_before_in"}

	working_hours = round((out_time - in_time).total_seconds() / 3600.0, 2)

	existing = frappe.get_all(
		"Attendance",
		filters={"employee": employee, "attendance_date": day, "docstatus": ["!=", 2]},
		fields=["name", "docstatus", "status", "modify_half_day_status"],
		order_by="docstatus desc, creation desc",
		limit=1,
	)
	if existing:
		row = existing[0]
		if cint(row.docstatus) == 1 and row.status == "Half Day" and cint(row.modify_half_day_status):
			frappe.db.set_value(
				"Attendance",
				row.name,
				{
					"in_time": in_time,
					"out_time": out_time,
					"working_hours": working_hours,
					"standard_working_hours": 0.0,
					"actual_overtime_duration": working_hours,
					"half_day_status": "Present",
					"modify_half_day_status": 0,
					"missing_checkout": 0,
					"working_hours_source": "Actual Logs",
					"source_checkin": first_in.name,
					"source_checkout": last_out.name,
				},
				update_modified=False,
			)
			stamp_employee_date(employee, day)
			_link_logs(logs, row.name)
			return {"status": "updated", "attendance": row.name, "working_hours": working_hours}
		return {"status": "skipped", "reason": "attendance_exists", "attendance": row.name}

	# Never resurrect an Attendance manually cancelled by HR; a cancelled Leave Attendance does not block real work.
	cancelled_non_leave = frappe.db.sql(
		"""
		SELECT name FROM `tabAttendance`
		WHERE employee = %s AND attendance_date = %s AND docstatus = 2 AND COALESCE(leave_application, '') = ''
		LIMIT 1
		""",
		(employee, day),
	)
	if cancelled_non_leave:
		_skip_logs(logs)
		return {"status": "skipped", "reason": "cancelled_attendance", "attendance": cancelled_non_leave[0][0]}

	att = frappe.get_doc(
		{
			"doctype": "Attendance",
			"employee": employee,
			"company": emp.company,
			"attendance_date": day,
			"status": "Present",
			"shift": None,
			"in_time": in_time,
			"out_time": out_time,
			"working_hours": working_hours,
			"standard_working_hours": 0.0,
			"actual_overtime_duration": working_hours,
			"late_entry": 0,
			"early_exit": 0,
			"missing_checkout": 0,
			"working_hours_source": "Actual Logs",
			"attendance_source": "Department" if (emp.department and not emp.outlet) else None,
			"source_checkin": first_in.name,
			"source_checkout": last_out.name,
		}
	)
	att.insert(ignore_permissions=True)
	att.submit()
	_link_logs(logs, att.name)
	return {"status": "created", "attendance": att.name, "working_hours": working_hours}


def process_offshift_attendance(employee: str, work_date) -> dict:
	"""Create/submit Present Attendance for one employee's off-shift IN+OUT pair on `work_date`."""
	previous_user = frappe.session.user
	frappe.set_user("Administrator")
	try:
		return _process_day_locked(employee, work_date)
	finally:
		frappe.set_user(previous_user)


def find_pending_offshift_pairs(from_date=None, to_date=None, employee: str | None = None) -> list[dict]:
	"""Return distinct (employee, work_date) pairs with unlinked off-shift IN and OUT logs."""
	conditions = [
		"(attendance IS NULL OR attendance = '')",
		"skip_auto_attendance = 0",
		"(shift IS NULL OR shift = '')",
		"(attendance_source IS NULL OR attendance_source != 'Outlet')",
	]
	values = frappe._dict()
	if from_date:
		conditions.append("time >= %(from_dt)s")
		values.from_dt = datetime.combine(getdate(from_date), time.min)
	if to_date:
		conditions.append("time < %(to_dt_exclusive)s")
		values.to_dt_exclusive = datetime.combine(getdate(to_date) + timedelta(days=1), time.min)
	if employee:
		conditions.append("employee = %(employee)s")
		values.employee = employee

	where_clause = " AND ".join(conditions)
	return frappe.db.sql(
		f"""
		SELECT employee, DATE(time) AS work_date
		FROM `tabEmployee Checkin`
		WHERE {where_clause}
		GROUP BY employee, DATE(time)
		HAVING SUM(CASE WHEN log_type = 'IN' THEN 1 ELSE 0 END) > 0
			AND SUM(CASE WHEN log_type = 'OUT' THEN 1 ELSE 0 END) > 0
		ORDER BY work_date ASC, employee ASC
		""",
		values,
		as_dict=True,
	)


def recover_offshift_attendances(from_date=None, to_date=None, employee: str | None = None) -> dict:
	"""Hourly job & backfill: process all pending off-shift IN+OUT pairs safely inside savepoints."""
	pairs = find_pending_offshift_pairs(from_date=from_date, to_date=to_date, employee=employee)
	summary = {"total": len(pairs), "created": 0, "updated": 0, "skipped": 0, "errors": 0}
	if not pairs:
		return summary

	for pair in pairs:
		frappe.db.savepoint("offshift_attendance")
		try:
			res = process_offshift_attendance(pair.employee, pair.work_date)
			status = res.get("status")
			if status == "created":
				summary["created"] += 1
			elif status == "updated":
				summary["updated"] += 1
			else:
				summary["skipped"] += 1
		except Exception:
			frappe.db.rollback(save_point="offshift_attendance")
			summary["errors"] += 1
			frappe.log_error(
				title=f"Off-shift Attendance gagal: {pair.employee} {pair.work_date}",
				message=frappe.get_traceback(),
				reference_doctype="Employee",
				reference_name=pair.employee,
				defer_insert=True,
			)
	return summary


@frappe.whitelist()
def backfill_offshift_attendances(from_date=None, to_date=None, employee: str | None = None) -> dict:
	"""HR-facing API to backfill Attendance for existing unlinked off-shift IN+OUT check-ins."""
	if frappe.session.user != "Administrator" and not (set(HR_ROLES) & set(frappe.get_roles())):
		frappe.throw(_("Hanya HR yang dapat memproses Attendance off-shift."), frappe.PermissionError)
	if from_date and to_date and getdate(from_date) > getdate(to_date):
		frappe.throw(_("Dari Tanggal tidak boleh lebih besar dari Sampai Tanggal."))
	return recover_offshift_attendances(from_date=from_date, to_date=to_date, employee=employee)
