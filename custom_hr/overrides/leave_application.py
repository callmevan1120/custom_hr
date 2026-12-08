import frappe
from frappe import _
from hrms.hr.doctype.leave_application.leave_application import LeaveApplication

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

	def validate_attendance(self):
		if not self.get("izin_per_jam"):
			super().validate_attendance()

	def update_attendance(self):
		if not self.get("izin_per_jam"):
			super().update_attendance()

	def cancel_attendance(self):
		if not self.get("izin_per_jam"):
			super().cancel_attendance()
