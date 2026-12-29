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

	def test_half_day_leave_allows_existing_present_attendance_on_half_day_date_only(self):
		from hrms.hr.doctype.leave_application.leave_application import AttendanceAlreadyMarkedError

		# Single-day half-day leave skips the half_day_date itself in Attendance check
		doc = self._make_doc(
			employee="EMP-1",
			from_date="2026-12-23",
			to_date="2026-12-23",
			half_day=1,
			half_day_date="2026-12-23",
		)
		with patch("frappe.get_all", return_value=[]) as get_all:
			doc.validate_attendance()
		filters = get_all.call_args.kwargs["filters"]
		self.assertIn(["attendance_date", "!=", frappe.utils.getdate("2026-12-23")], filters)

		# Multi-day leave with half_day_date still rejects Present Attendance on a full-day date
		multi = self._make_doc(
			employee="EMP-1",
			from_date="2026-12-21",
			to_date="2026-12-23",
			half_day=1,
			half_day_date="2026-12-23",
		)
		with (
			patch("frappe.get_all", return_value=[frappe._dict(name="ATT-1", attendance_date="2026-12-21")]),
			self.assertRaises(AttendanceAlreadyMarkedError),
		):
			multi.validate_attendance()

	def test_half_day_cancel_reverts_checkin_backed_attendance_and_unlinks_cancelled_checkins(self):
		doc = self._make_doc(
			name="HR-LAP-HD",
			employee="EMP-1",
			from_date="2026-12-22",
			to_date="2026-12-23",
			half_day=1,
			half_day_date="2026-12-23",
			docstatus=2,
		)
		rows = [
			frappe._dict(name="ATT-FULL", attendance_date="2026-12-22", status="On Leave", half_day_status=None, in_time=None, out_time=None, leave_application="HR-LAP-HD"),
			frappe._dict(name="ATT-HALF", attendance_date="2026-12-23", status="Half Day", half_day_status="Present", in_time="2026-12-23 08:00:00", out_time="2026-12-23 12:00:00", leave_application="HR-LAP-HD"),
		]
		with (
			patch("frappe.get_all", return_value=rows),
			patch("frappe.db.exists", return_value=None),
			patch("frappe.db.set_value") as set_value,
			patch("frappe.db.sql") as mock_sql,
		):
			doc.cancel_attendance()

		set_value.assert_any_call("Attendance", "ATT-FULL", {"docstatus": 2, "source_checkin": None, "source_checkout": None})
		mock_sql.assert_called_once_with(
			"UPDATE `tabEmployee Checkin` SET attendance = NULL WHERE attendance = %s",
			("ATT-FULL",),
		)
		set_value.assert_any_call(
			"Attendance",
			"ATT-HALF",
			{
				"status": "Present",
				"leave_type": None,
				"leave_application": None,
				"half_day_status": None,
				"modify_half_day_status": 0,
			},
		)

		# Half Day with half_day_status="Absent" restores to "Absent", not "Present"
		absent_doc = self._make_doc(
			name="HR-LAP-ABS",
			employee="EMP-1",
			from_date="2026-12-24",
			to_date="2026-12-24",
			half_day=1,
			half_day_date="2026-12-24",
			docstatus=2,
		)
		absent_rows = [
			frappe._dict(name="ATT-HD-ABS", attendance_date="2026-12-24", status="Half Day", half_day_status="Absent", in_time="2026-12-24 08:00:00", out_time="2026-12-24 09:00:00", leave_application="HR-LAP-ABS"),
		]
		with (
			patch("frappe.get_all", return_value=absent_rows),
			patch("frappe.db.exists", return_value=None),
			patch("frappe.db.set_value") as set_value2,
		):
			absent_doc.cancel_attendance()
		set_value2.assert_called_once_with(
			"Attendance",
			"ATT-HD-ABS",
			{
				"status": "Absent",
				"leave_type": None,
				"leave_application": None,
				"half_day_status": None,
				"modify_half_day_status": 0,
			},
		)

		# Full-day leave cancel also unlinks Employee Checkin.attendance so Outlet sessions can recover
		full_doc = self._make_doc(
			name="HR-LAP-FULL",
			employee="EMP-1",
			from_date="2026-12-25",
			to_date="2026-12-25",
			half_day=0,
			half_day_date=None,
			docstatus=2,
		)
		full_rows = [
			frappe._dict(name="ATT-LEAVE-ONLY", attendance_date="2026-12-25", status="On Leave", half_day_status=None, in_time=None, out_time=None, leave_application="HR-LAP-FULL"),
		]
		with (
			patch("frappe.get_all", return_value=full_rows),
			patch("frappe.db.exists", return_value=None),
			patch("frappe.db.set_value") as set_value3,
			patch("frappe.db.sql") as mock_sql3,
		):
			full_doc.cancel_attendance()
		set_value3.assert_called_once_with(
			"Attendance", "ATT-LEAVE-ONLY", {"docstatus": 2, "source_checkin": None, "source_checkout": None}
		)
		mock_sql3.assert_called_once_with(
			"UPDATE `tabEmployee Checkin` SET attendance = NULL WHERE attendance = %s",
			("ATT-LEAVE-ONLY",),
		)

	def test_live_half_day_leave_approval_updates_present_attendance_and_cancel_restores_it(self):
		emp = frappe.get_all("Employee", filters={"status": "Active"}, fields=["name", "company"], limit=1)
		leave_type = frappe.db.get_value("Leave Type", {"is_lwp": 1}, "name") or frappe.db.get_value("Leave Type", {"allow_negative": 1}, "name")
		if not emp or not leave_type:
			return
		day = "2099-08-12"
		frappe.db.savepoint("test_half_day_live")
		try:
			att = frappe.get_doc({
				"doctype": "Attendance",
				"employee": emp[0].name,
				"company": emp[0].company,
				"attendance_date": day,
				"status": "Present",
				"in_time": f"{day} 08:00:00",
				"out_time": f"{day} 12:00:00",
				"working_hours": 4.0,
			}).insert(ignore_permissions=True)
			att.submit()

			la = frappe.get_doc({
				"doctype": "Leave Application",
				"employee": emp[0].name,
				"company": emp[0].company,
				"leave_type": leave_type,
				"from_date": day,
				"to_date": day,
				"half_day": 1,
				"half_day_date": day,
				"description": "Izin setengah hari keperluan keluarga",
				"status": "Approved",
			})
			la.flags.defer_submit_until_attachment = True
			la.insert(ignore_permissions=True)
			# Attach a file so before_submit mandatory-attachment check passes
			frappe.get_doc({
				"doctype": "File",
				"attached_to_doctype": "Leave Application",
				"attached_to_name": la.name,
				"file_name": "bukti.txt",
				"content": b"ok",
				"is_private": 1,
			}).insert(ignore_permissions=True)
			la.submit()

			updated = frappe.db.get_value(
				"Attendance",
				att.name,
				["status", "half_day_status", "leave_type", "leave_application", "in_time", "out_time", "working_hours", "docstatus"],
				as_dict=True,
			)
			self.assertEqual(updated.status, "Half Day")
			self.assertEqual(updated.half_day_status, "Present")
			self.assertEqual(updated.leave_type, leave_type)
			self.assertEqual(updated.leave_application, la.name)
			self.assertEqual(updated.docstatus, 1)
			self.assertEqual(str(updated.in_time), f"{day} 08:00:00")
			self.assertEqual(float(updated.working_hours), 4.0)

			# Cancelling the Half Day leave restores the check-in-backed Attendance back to Present
			la.reload()
			la.cancel()
			restored = frappe.db.get_value(
				"Attendance",
				att.name,
				["status", "half_day_status", "leave_type", "leave_application", "docstatus"],
				as_dict=True,
			)
			self.assertEqual(restored.status, "Present")
			self.assertIsNone(restored.half_day_status)
			self.assertIsNone(restored.leave_type)
			self.assertIsNone(restored.leave_application)
			self.assertEqual(restored.docstatus, 1)
		finally:
			frappe.db.rollback(save_point="test_half_day_live")
