"""Mandatory reason (description) and attachment rules for Leave Application."""

import base64
import io
import unittest
from unittest.mock import MagicMock, patch

import frappe
from PIL import Image

from custom_hr.api import leave as leave_api
from custom_hr.overrides.leave_application import (
	CustomLeaveApplication,
	prevent_removing_last_leave_attachment,
)


def _sample_image_b64(fmt: str = "WEBP") -> str:
	buf = io.BytesIO()
	Image.new("RGB", (16, 16), color=(20, 120, 200)).save(buf, format=fmt)
	return base64.b64encode(buf.getvalue()).decode("ascii")


class TestLeaveValidation(unittest.TestCase):
	def _make_doc(self, **overrides):
		doc = CustomLeaveApplication.__new__(CustomLeaveApplication)
		doc.doctype = "Leave Application"
		doc.name = "HR-LAP-TEST-1"
		doc.status = "Open"
		doc.leave_workflow_state = "Open"
		doc.izin_per_jam = 0
		doc.description = "Sakit"
		for k, v in overrides.items():
			setattr(doc, k, v)
		return doc

	def test_validate_rejects_empty_or_whitespace_description(self):
		for bad in (None, "", "   \n  "):
			doc = self._make_doc(description=bad)
			with (
				patch("hrms.hr.doctype.leave_application.leave_application.LeaveApplication.validate"),
				patch("frappe.throw", side_effect=frappe.ValidationError),
				self.assertRaises(frappe.ValidationError),
			):
				doc.validate()

		good = self._make_doc(description="Sakit demam")
		with patch("hrms.hr.doctype.leave_application.leave_application.LeaveApplication.validate"):
			good.validate()

	def test_validate_requires_attachment_when_entering_approval_stages(self):
		for stage in ("Menunggu PL", "Menunggu SPV", "Menunggu Approver 1", "Menunggu HRD", "Approved"):
			doc = self._make_doc(leave_workflow_state=stage, status="Open")
			with (
				self.subTest(stage=stage),
				patch("hrms.hr.doctype.leave_application.leave_application.LeaveApplication.validate"),
				patch("frappe.db.exists", return_value=None),
				patch("frappe.throw", side_effect=frappe.ValidationError),
				self.assertRaises(frappe.ValidationError),
			):
				doc.validate()

		# With an attachment, advancing is allowed
		ok = self._make_doc(leave_workflow_state="Menunggu PL", status="Open")
		with (
			patch("hrms.hr.doctype.leave_application.leave_application.LeaveApplication.validate"),
			patch("frappe.db.exists", return_value="FILE-1"),
		):
			ok.validate()

		# Open draft (before attaching) and Rejected/Cancelled are allowed without attachments
		for stage, status in (("Open", "Open"), ("Rejected", "Rejected"), ("Cancelled", "Cancelled")):
			doc = self._make_doc(leave_workflow_state=stage, status=status)
			with (
				self.subTest(stage=stage),
				patch("hrms.hr.doctype.leave_application.leave_application.LeaveApplication.validate"),
				patch("frappe.db.exists", return_value=None),
			):
				doc.validate()

	def test_before_submit_requires_attachment_unless_rejected(self):
		no_file = self._make_doc(status="Approved")
		with (
			patch("frappe.db.exists", return_value=None),
			patch("frappe.throw", side_effect=frappe.ValidationError),
			self.assertRaises(frappe.ValidationError),
		):
			no_file.before_submit()

		with_file = self._make_doc(status="Approved")
		with patch("frappe.db.exists", return_value="FILE-1"):
			with_file.before_submit()

		rejected = self._make_doc(status="Rejected")
		with patch("frappe.db.exists", return_value=None):
			rejected.before_submit()

	def test_prevent_removing_last_leave_attachment(self):
		file_doc = frappe._dict(name="FILE-1", attached_to_doctype="Leave Application", attached_to_name="HR-LAP-1")

		# Blocks deleting the only attachment on an in-flight / approved request
		with (
			patch("frappe.db.get_value", return_value=frappe._dict(status="Open", docstatus=0, leave_workflow_state="Menunggu PL")),
			patch("frappe.db.count", return_value=0),
			self.assertRaises(frappe.ValidationError),
		):
			prevent_removing_last_leave_attachment(file_doc)

		# Allows deleting if another attachment exists
		with (
			patch("frappe.db.get_value", return_value=frappe._dict(status="Open", docstatus=0, leave_workflow_state="Menunggu PL")),
			patch("frappe.db.count", return_value=1),
		):
			prevent_removing_last_leave_attachment(file_doc)

		# Allows deleting when parent Leave Application is Open, Rejected, or already deleted
		for parent in (
			None,
			frappe._dict(status="Open", docstatus=0, leave_workflow_state="Open"),
			frappe._dict(status="Rejected", docstatus=1, leave_workflow_state="Rejected"),
		):
			with patch("frappe.db.get_value", return_value=parent):
				prevent_removing_last_leave_attachment(file_doc)

	def test_atomic_create_rejects_missing_or_invalid_attachments_before_insert(self):
		with patch("frappe.get_doc") as make_doc:
			with self.assertRaises(frappe.ValidationError):
				leave_api.create_leave_with_attachments({"employee": "EMP-1", "description": "Sakit"}, [])
			with self.assertRaises(frappe.ValidationError):
				leave_api.create_leave_with_attachments(
					{"employee": "EMP-1", "description": "Sakit"},
					[{"filename": "virus.exe", "content": base64.b64encode(b"MZ1234").decode("ascii")}],
				)
			make_doc.assert_not_called()

	def test_atomic_create_normalizes_webp_inserts_files_and_submits_workflow(self):
		leave_doc = MagicMock()
		leave_doc.name = "HR-LAP-NEW"
		leave_doc.flags = frappe._dict()
		leave_doc.as_dict.return_value = {"name": "HR-LAP-NEW", "leave_workflow_state": "Menunggu PL"}
		file_doc = MagicMock()
		created = []

		def get_doc(payload):
			created.append(payload)
			return leave_doc if payload.get("doctype") == "Leave Application" else file_doc

		with (
			patch("frappe.get_doc", side_effect=get_doc),
			patch("custom_hr.api.leave.submit_to_approver") as submit_wf,
		):
			result = leave_api.create_leave_with_attachments(
				{"employee": "EMP-1", "description": "Sakit demam"},
				[{"filename": "surat.webp", "content": _sample_image_b64("WEBP")}],
			)

		self.assertEqual(result["name"], "HR-LAP-NEW")
		leave_doc.insert.assert_called_once_with()
		file_doc.insert.assert_called_once_with()
		self.assertEqual(created[1]["doctype"], "File")
		self.assertEqual(created[1]["attached_to_name"], "HR-LAP-NEW")
		self.assertTrue(created[1]["file_name"].endswith(".jpg"))
		submit_wf.assert_called_once_with(leave_doc)
		self.assertFalse(leave_doc.flags.defer_submit_until_attachment)
