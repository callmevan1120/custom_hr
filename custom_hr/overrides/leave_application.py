import frappe
from frappe import _
from hrms.hr.doctype.leave_application.leave_application import LeaveApplication


class CustomLeaveApplication(LeaveApplication):
	"""Izin per jam keeps attendance untouched; reason and attachment are mandatory on submissions."""

	def validate(self):
		super().validate()
		if not (self.description or "").strip():
			frappe.throw(_("Alasan pengajuan izin wajib diisi."))

	def before_submit(self):
		if hasattr(super(), "before_submit"):
			super().before_submit()
		if self.status != "Rejected" and not frappe.db.exists(
			"File",
			{"attached_to_doctype": "Leave Application", "attached_to_name": self.name},
		):
			frappe.throw(_("Lampiran wajib diunggah sebelum pengajuan izin disubmit/disetujui."))

	def validate_attendance(self):
		if not self.get("izin_per_jam"):
			super().validate_attendance()

	def update_attendance(self):
		if not self.get("izin_per_jam"):
			super().update_attendance()

	def cancel_attendance(self):
		if not self.get("izin_per_jam"):
			super().cancel_attendance()
