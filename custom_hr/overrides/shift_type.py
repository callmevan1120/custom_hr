# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Keep native sources working on shared shifts; outlet sessions use T08/T09."""

import frappe
from frappe import _
from frappe.utils import get_datetime, get_time, getdate, now_datetime

from hrms.hr.doctype.shift_type.shift_type import ShiftType as BaseShiftType
from hrms.hr.doctype.shift_assignment.shift_assignment import get_employee_shift

from custom_hr.services.attendance_duration import missing_checkout_working_hours
from custom_hr.services.business_trip import active_business_trip
from custom_hr.services.outlet_scheduler import native_absence_is_managed

PREFERRED_OVERTIME_TYPE = "Lembur"


def overtime_marker() -> str | None:
	"""The Overtime Type stamped on an overtime-allowing shift: Lembur, else the first active one there is."""
	names = frappe.get_all("Overtime Type", filters={"disabled": 0}, pluck="name", order_by="name asc")
	if PREFERRED_OVERTIME_TYPE in names:
		return PREFERRED_OVERTIME_TYPE
	return names[0] if names else None


class CustomShiftType(BaseShiftType):
	def validate(self):
		super().validate()
		self.fill_overtime_marker()

	def fill_overtime_marker(self):
		"""Allow Overtime is the only switch; the Overtime Type field is hidden.

		HRMS records actual overtime on Attendance only when the shift carries an Overtime Type
		(employee_checkin.py), so it is filled here as a marker. The type that counts is the one
		chosen on the Overtime Request: pay, hour caps and reports read that one.
		"""
		if not self.allow_overtime:
			return
		if self.overtime_type and frappe.db.exists("Overtime Type", self.overtime_type):
			return
		self.overtime_type = overtime_marker()
		if not self.overtime_type:
			frappe.throw(_("Buat minimal satu Overtime Type dulu sebelum mengizinkan lembur pada shift."))

	def _native_logs(self, logs):
		if not logs:
			return []
		# Recheck persisted provenance even when _process receives queued/cached
		# logs without custom fields. NULL/empty legacy sources remain native.
		outlet_names = set(frappe.get_all(
			"Employee Checkin", filters={"name": ["in", [row["name"] for row in logs]], "attendance_source": "Outlet"}, pluck="name",
		))
		native = [row for row in logs if row["name"] not in outlet_names]
		departments = self._department_names(native)
		for row in native:
			row["department_mode"] = row["name"] in departments
		return native

	def _department_names(self, logs):
		if not logs:
			return set()
		return set(frappe.get_all(
			"Employee Checkin", filters={"name": ["in", [row["name"] for row in logs]], "attendance_source": "Department"}, pluck="name",
		))

	def _without_open_department_sessions(self, logs):
		"""A Department IN with no OUT is judged only after its check-out deadline (end of the shift day).

		Native pulls last_sync_of_checkin forward after any OUT, which would otherwise close colleagues' open days.
		"""
		groups = {}
		for row in logs:
			groups.setdefault((row.get("employee"), row.get("shift_start")), []).append(row)
		now = now_datetime()
		held = set()
		for group in groups.values():
			open_session = all(row.get("department_mode") for row in group) and not any(row.get("log_type") == "OUT" for row in group)
			if open_session and now <= get_datetime(group[0].get("shift_actual_end")):
				held.update(row["name"] for row in group)
		return [row for row in logs if row["name"] not in held]

	def get_attendance(self, logs, working_hours_threshold_for_absent, working_hours_threshold_for_half_day):
		status, hours, late_entry, early_exit, in_time, out_time = super().get_attendance(
			logs, working_hours_threshold_for_absent, working_hours_threshold_for_half_day
		)
		first = logs[0]
		work_day = first.get("shift_start") or first.get("time")
		trip = (
			next(
				(
					row.get("travel_request") or row.get("perjalanan_dinas")
					for row in logs
					if row.get("travel_request") or row.get("perjalanan_dinas")
				),
				None,
			)
			or active_business_trip(first.get("employee"), getdate(work_day) if work_day else None)
		)
		if trip:
			late_entry = False
			early_exit = False
		if in_time and not out_time and first.get("department_mode"):
			# Missing check-out: count as Present from max(shift_start, in_time) until shift_end
			hours = missing_checkout_working_hours(in_time, first.get("shift_start"), first.get("shift_end"))
			return "Present", hours, late_entry, False, in_time, None
		return status, hours, late_entry, early_exit, in_time, out_time

	def mark_absent_for_dates_with_no_attendance(self, employee):
		frappe.db.get_value("Employee", employee, "name", for_update=True)
		return super().mark_absent_for_dates_with_no_attendance(employee)

	def get_employee_checkins(self, employee: str | None = None, *, sync_cutoff=None) -> list[dict]:
		if employee or sync_cutoff:
			filters = {
				"skip_auto_attendance": 0,
				"attendance": ("is", "not set"),
				"time": (">=", self.process_attendance_after),
				"shift_actual_end": ("<", sync_cutoff or self.last_sync_of_checkin),
				"shift": self.name,
				"offshift": 0,
			}
			if employee:
				filters["employee"] = employee
			logs = frappe.get_all(
				"Employee Checkin",
				fields=[
					"name",
					"employee",
					"log_type",
					"time",
					"shift",
					"shift_start",
					"shift_end",
					"shift_actual_start",
					"shift_actual_end",
					"device_id",
					"overtime_type",
				],
				filters=filters,
				order_by="employee,time",
			)
		else:
			logs = super().get_employee_checkins()
		return self._without_open_department_sessions(self._native_logs(logs))

	def _process(self, logs):
		return super()._process(self._native_logs(logs))

	def get_dates_for_attendance(self, employee):
		return [day for day in super().get_dates_for_attendance(employee) if not native_absence_is_managed(employee, day)]

	def mark_absent_for_half_day_dates(self, employee):
		# Native has no date-filter hook here. Retain its algorithm verbatim for
		# unmanaged dates, but never infer Absent for outlet-owned half days.
		rows = frappe.get_all(
			"Attendance", filters={"employee": employee, "status": "Half Day", "modify_half_day_status": 1, "attendance_date": ["<=", get_datetime(self.last_sync_of_checkin).date()]},
			fields=["name", "attendance_date"],
		)
		for row in rows:
			if native_absence_is_managed(employee, row.attendance_date):
				continue
			timestamp = get_datetime(f"{row.attendance_date} {get_time(self.start_time)}")
			details = get_employee_shift(employee, timestamp, True)
			if details and details.shift_type.name == self.name and details.actual_end < get_datetime(self.last_sync_of_checkin):
				frappe.db.set_value("Attendance", row.name, {"shift": self.name, "half_day_status": "Absent", "modify_half_day_status": 0})
				frappe.get_doc({"doctype": "Comment", "comment_type": "Comment", "reference_doctype": "Attendance", "reference_name": row.name, "content": _("Employee was marked Absent for other half due to missing Employee Checkins.")}).insert(ignore_permissions=True)
