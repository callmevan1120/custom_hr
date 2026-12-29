import frappe
from frappe import _
from frappe.utils import cint, formatdate, get_link_to_form, getdate
from hrms.hr.doctype.leave_application.leave_application import (
	AttendanceAlreadyMarkedError,
	LeaveApplication,
	is_lwp,
)

from custom_hr.services.leave_date_policy import (
	get_leave_type_date_policy,
	validate_leave_application_dates,
)

ATTACHMENT_EXEMPT_WORKFLOW_STATES = frozenset({"", "Open", "Rejected", "Cancelled", "Rejected (Draft Lama)"})


def has_leave_attachment(name: str | None) -> bool:
	if not name:
		return False
	return bool(
		frappe.db.exists(
			"File",
			{"attached_to_doctype": "Leave Application", "attached_to_name": name},
		)
	)


def prevent_removing_last_leave_attachment(doc, method=None) -> None:
	"""File on_trash: block deleting the last attachment of an active/submitted Leave Application."""
	if frappe.flags.in_patch or frappe.flags.in_migrate:
		return
	if doc.get("attached_to_doctype") != "Leave Application" or not doc.get("attached_to_name"):
		return
	parent = frappe.db.get_value(
		"Leave Application",
		doc.attached_to_name,
		["status", "docstatus", "leave_workflow_state"],
		as_dict=True,
	)
	if not parent:
		return  # Parent Leave Application itself is being deleted
	if parent.docstatus == 2 or parent.status in ("Rejected", "Cancelled"):
		return
	state = (parent.get("leave_workflow_state") or "").strip()
	if state in ATTACHMENT_EXEMPT_WORKFLOW_STATES and parent.docstatus == 0:
		return
	remaining = frappe.db.count(
		"File",
		{
			"attached_to_doctype": "Leave Application",
			"attached_to_name": doc.attached_to_name,
			"name": ["!=", doc.name],
		},
	)
	if remaining < 1:
		frappe.throw(
			_("Minimal satu lampiran wajib ada pada pengajuan izin ini. Unggah lampiran pengganti terlebih dahulu sebelum menghapus.")
		)


class CustomLeaveApplication(LeaveApplication):
	"""Izin per jam keeps attendance untouched; reason and attachment are mandatory on submissions."""

	def validate_dates(self):
		policy = get_leave_type_date_policy(self.get("leave_type"))
		if policy.perbolehkan_backdate:
			# Per-Leave-Type backdate permission overrides HR Settings' global backdate block.
			if self.from_date and self.to_date and (getdate(self.to_date) < getdate(self.from_date)):
				frappe.throw(_("To date cannot be before from date"))
			if callable(getattr(self, "validate_half_day_date", None)):
				self.validate_half_day_date()
			elif (
				self.half_day
				and self.half_day_date
				and (
					getdate(self.half_day_date) < getdate(self.from_date)
					or getdate(self.half_day_date) > getdate(self.to_date)
				)
			):
				frappe.throw(_("Half Day Date should be between From Date and To Date"))
			if not is_lwp(self.leave_type):
				self.validate_dates_across_allocation()
				self.validate_back_dated_application()
		else:
			super().validate_dates()
		validate_leave_application_dates(self)

	def validate(self):
		super().validate()
		if not (self.description or "").strip():
			frappe.throw(_("Alasan pengajuan izin wajib diisi."))
		state = (self.get("leave_workflow_state") or "").strip()
		if (
			state not in ATTACHMENT_EXEMPT_WORKFLOW_STATES
			and self.status not in ("Rejected", "Cancelled")
			and not has_leave_attachment(self.name)
		):
			frappe.throw(_("Lampiran wajib diunggah sebelum pengajuan izin diajukan atau disetujui."))

	def before_submit(self):
		if hasattr(super(), "before_submit"):
			super().before_submit()
		if self.status != "Rejected" and not has_leave_attachment(self.name):
			frappe.throw(_("Lampiran wajib diunggah sebelum pengajuan izin disubmit/disetujui."))

	def _effective_half_day_date(self):
		if not cint(self.get("half_day")):
			return None
		if self.get("half_day_date"):
			return getdate(self.half_day_date)
		if self.get("from_date") and self.get("to_date") and getdate(self.from_date) == getdate(self.to_date):
			return getdate(self.from_date)
		return None

	def validate_attendance(self):
		if self.get("izin_per_jam"):
			return
		half_day_date = self._effective_half_day_date()
		if not half_day_date:
			super().validate_attendance()
			return

		# Allow Half Day leave even when the employee already has a Present/WFH Attendance on half_day_date;
		# full-day dates in a multi-day range still reject existing Present/WFH Attendance.
		attendance_dates = frappe.get_all(
			"Attendance",
			filters=[
				["employee", "=", self.employee],
				["attendance_date", "between", [self.from_date, self.to_date]],
				["attendance_date", "!=", half_day_date],
				["status", "in", ["Present", "Work From Home"]],
				["docstatus", "=", 1],
				["half_day_status", "!=", "Absent"],
			],
			fields=["name", "attendance_date"],
			order_by="attendance_date",
		)
		if attendance_dates:
			frappe.throw(
				_("Attendance for employee {0} is already marked for the following dates: {1}").format(
					self.employee,
					(
						"<br><ul><li>"
						+ "</li><li>".join(
							get_link_to_form("Attendance", a.name, label=formatdate(a.attendance_date))
							for a in attendance_dates
						)
						+ "</li></ul>"
					),
				),
				AttendanceAlreadyMarkedError,
			)

	def update_attendance(self):
		if not self.get("izin_per_jam"):
			super().update_attendance()

	def cancel_attendance(self):
		if self.get("izin_per_jam") or self.docstatus != 2:
			return
		half_day_date = self._effective_half_day_date()

		attendances = frappe.get_all(
			"Attendance",
			filters={
				"employee": self.employee,
				"attendance_date": ["between", [self.from_date, self.to_date]],
				"docstatus": ["<", 2],
				"status": ["in", ["On Leave", "Half Day"]],
			},
			fields=["name", "attendance_date", "status", "half_day_status", "in_time", "out_time", "leave_application"],
			ignore_permissions=True,
		)
		for row in attendances:
			if row.leave_application and row.leave_application != self.name:
				continue
			has_checkin_work = bool(
				row.in_time
				or row.out_time
				or frappe.db.exists("Employee Checkin", {"attendance": row.name})
			)
			if half_day_date and row.status == "Half Day" and getdate(row.attendance_date) == half_day_date and has_checkin_work:
				# Restore check-in-backed Attendance without losing an Absent half-day classification.
				restored_status = "Absent" if row.get("half_day_status") == "Absent" else "Present"
				frappe.db.set_value(
					"Attendance",
					row.name,
					{
						"status": restored_status,
						"leave_type": None,
						"leave_application": None,
						"half_day_status": None,
						"modify_half_day_status": 0,
					},
				)
			else:
				frappe.db.set_value(
					"Attendance",
					row.name,
					{"docstatus": 2, "source_checkin": None, "source_checkout": None},
				)
				# Unlink check-ins so real Outlet/auto-attendance sessions on this date can be recovered.
				frappe.db.sql("UPDATE `tabEmployee Checkin` SET attendance = NULL WHERE attendance = %s", (row.name,))
