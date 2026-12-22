import frappe
from hrms.hr.doctype.attendance.attendance import Attendance


class CustomAttendance(Attendance):
	"""Izin per jam and read-only source check-in unlinking on cancel/delete."""

	def check_leave_record(self):
		status, leave_type, leave_application = self.status, self.leave_type, self.leave_application
		super().check_leave_record()
		if self.leave_application and frappe.db.get_value("Leave Application", self.leave_application, "izin_per_jam"):
			self.status, self.leave_type, self.leave_application = status, leave_type, leave_application

	def on_cancel(self):
		super().on_cancel()
		self._clear_source_checkins()

	def on_trash(self):
		if hasattr(super(), "on_trash"):
			super().on_trash()
		self._clear_source_checkins()

	def _clear_source_checkins(self):
		updates = {}
		for field in ("source_checkin", "source_checkout"):
			if self.get(field) and frappe.db.has_column("Attendance", field):
				updates[field] = None
				setattr(self, field, None)
		if updates:
			frappe.db.set_value("Attendance", self.name, updates, update_modified=False)
