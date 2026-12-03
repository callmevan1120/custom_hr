"""Mandatory reason (description) and attachment rules for Leave Application."""

import unittest
from unittest.mock import patch

import frappe

from custom_hr.overrides.leave_application import CustomLeaveApplication


class TestLeaveValidation(unittest.TestCase):
	def _make_doc(self, **overrides):
		doc = CustomLeaveApplication.__new__(CustomLeaveApplication)
		doc.doctype = "Leave Application"
		doc.name = "HR-LAP-TEST-1"
		doc.status = "Approved"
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
