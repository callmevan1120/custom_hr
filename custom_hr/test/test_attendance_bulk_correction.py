import datetime
import unittest
from unittest.mock import MagicMock, patch

import frappe

from custom_hr.services import attendance_bulk_correction as svc


class TestAttendanceBulkCorrection(unittest.TestCase):
	def test_non_hr_user_is_rejected(self):
		with patch.dict(frappe.session, {"user": "staff@example.com"}), patch.object(
			frappe, "get_roles", return_value=["Employee"]
		):
			with self.assertRaises(frappe.PermissionError):
				svc.preview_bulk_correction(from_date="2026-12-01", to_date="2026-12-05")
			with self.assertRaises(frappe.PermissionError):
				svc.apply_bulk_correction(
					action="cancel",
					reason="Libur",
					from_date="2026-12-01",
					to_date="2026-12-05",
				)

	def test_validation_guards_reason_action_dates_and_leave_type(self):
		with self.assertRaises(frappe.ValidationError):
			svc.apply_bulk_correction(action="invalid", reason="Test", attendance_names=["ATT-1"])
		with self.assertRaises(frappe.ValidationError):
			svc.apply_bulk_correction(action="cancel", reason="   ", attendance_names=["ATT-1"])
		with self.assertRaises(frappe.ValidationError):
			svc.apply_bulk_correction(
				action="change_status",
				reason="Test",
				new_status="On Leave",
				attendance_names=["ATT-1"],
			)
		with self.assertRaises(frappe.ValidationError):
			svc.preview_bulk_correction(from_date="2026-12-10", to_date="2026-12-01")
		with self.assertRaises(frappe.ValidationError):
			svc.preview_bulk_correction()

	def test_preview_returns_count_sample_and_leave_linked_count(self):
		mock_rows = [
			frappe._dict(
				name="ATT-1",
				employee="EMP-1",
				employee_name="Budi",
				attendance_date=datetime.date(2026, 12, 1),
				status="Absent",
				department="IT - ROPI",
				outlet=None,
				leave_application=None,
			),
			frappe._dict(
				name="ATT-2",
				employee="EMP-2",
				employee_name="Ani",
				attendance_date=datetime.date(2026, 12, 1),
				status="On Leave",
				department="IT - ROPI",
				outlet=None,
				leave_application="HR-LAP-001",
			),
		]
		with patch.object(svc, "find_target_attendances", return_value=mock_rows):
			res = svc.preview_bulk_correction(from_date="2026-12-01", to_date="2026-12-01")

		self.assertEqual(res["count"], 2)
		self.assertEqual(res["leave_linked_count"], 1)
		self.assertEqual([r["name"] for r in res["sample"]], ["ATT-1", "ATT-2"])

	def test_cancel_action_cancels_submitted_absent_and_skips_leave_linked(self):
		absent_doc = MagicMock()
		absent_doc.name = "ATT-ABS-1"
		absent_doc.docstatus = 1
		absent_doc.status = "Absent"
		absent_doc.get = lambda k, d=None: None if k == "leave_application" else d

		leave_doc = MagicMock()
		leave_doc.name = "ATT-LV-1"
		leave_doc.docstatus = 1
		leave_doc.status = "On Leave"
		leave_doc.get = lambda k, d=None: "HR-LAP-1" if k == "leave_application" else d

		target_rows = [
			frappe._dict(name="ATT-ABS-1", employee_name="Budi"),
			frappe._dict(name="ATT-LV-1", employee_name="Ani"),
		]
		docs = {"ATT-ABS-1": absent_doc, "ATT-LV-1": leave_doc}
		with (
			patch.object(svc, "find_target_attendances", return_value=target_rows),
			patch.object(frappe, "get_doc", side_effect=lambda _dt, name: docs[name]),
		):
			res = svc.apply_bulk_correction(
				action=svc.ACTION_CANCEL,
				reason="Perubahan jadwal libur Department",
				attendance_names=["ATT-ABS-1", "ATT-LV-1"],
			)

		self.assertEqual(res["total"], 2)
		self.assertEqual(res["processed"], 1)
		self.assertEqual(res["skipped"], 1)
		self.assertEqual(res["skipped_leave"], 1)
		self.assertEqual(res["errors"], 0)
		absent_doc.cancel.assert_called_once()
		absent_doc.add_comment.assert_called_once()
		leave_doc.cancel.assert_not_called()

	def test_change_status_amends_doc_clears_penalties_and_relinks_checkins(self):
		old_doc = MagicMock()
		old_doc.name = "ATT-OLD-1"
		old_doc.docstatus = 1
		old_doc.status = "Absent"
		old_doc.leave_type = None
		old_doc.get = lambda k, d=None: {
			"leave_application": None,
			"late_entry": 1,
			"early_exit": 0,
			"missing_checkout": 1,
		}.get(k, d)

		new_doc = MagicMock()
		new_doc.name = "ATT-OLD-1-1"

		with (
			patch.object(frappe, "get_doc", return_value=old_doc),
			patch.object(frappe, "get_all", return_value=["CKIN-1", "CKIN-2"]),
			patch.object(frappe, "copy_doc", return_value=new_doc),
			patch.object(frappe.db, "set_value") as mock_set_value,
		):
			res = svc._correct_one_attendance(
				"ATT-OLD-1",
				action=svc.ACTION_CHANGE_STATUS,
				reason="Karyawan hadir di lokasi proyek",
				new_status="Present",
				clear_penalties=True,
			)

		self.assertEqual(res, {"status": "processed", "old_name": "ATT-OLD-1", "new_name": "ATT-OLD-1-1"})
		old_doc.cancel.assert_called_once()
		self.assertEqual(new_doc.amended_from, "ATT-OLD-1")
		self.assertEqual(new_doc.status, "Present")
		self.assertEqual(new_doc.late_entry, 0)
		self.assertEqual(new_doc.early_exit, 0)
		self.assertEqual(new_doc.missing_checkout, 0)
		self.assertTrue(new_doc.flags.clear_missing_checkout)
		new_doc.insert.assert_called_once()
		new_doc.submit.assert_called_once()
		self.assertEqual(mock_set_value.call_count, 2)
		mock_set_value.assert_any_call("Employee Checkin", "CKIN-1", "attendance", "ATT-OLD-1-1", update_modified=False)
		mock_set_value.assert_any_call("Employee Checkin", "CKIN-2", "attendance", "ATT-OLD-1-1", update_modified=False)

	def test_live_clear_penalties_keeps_missing_checkout_zero_when_only_in_time_exists(self):
		emp = frappe.get_all("Employee", filters={"status": "Active"}, fields=["name", "company"], limit=1)
		if not emp:
			return
		frappe.db.savepoint("test_bulk_corr_missing_out")
		try:
			att = frappe.get_doc({
				"doctype": "Attendance",
				"employee": emp[0].name,
				"company": emp[0].company,
				"attendance_date": "2099-07-01",
				"status": "Present",
				"in_time": "2099-07-01 08:00:00",
			}).insert(ignore_permissions=True)
			att.submit()
			self.assertEqual(frappe.db.get_value("Attendance", att.name, "missing_checkout"), 1)

			res = svc.apply_bulk_correction(
				action=svc.ACTION_CHANGE_STATUS,
				reason="Bebaskan penalti tidak checkout",
				attendance_names=[att.name],
				new_status="Present",
				clear_penalties=1,
			)
			self.assertEqual(res["processed"], 1)
			amended = frappe.db.get_value(
				"Attendance", {"amended_from": att.name, "docstatus": 1}, ["name", "missing_checkout"], as_dict=True
			)
			self.assertIsNotNone(amended)
			self.assertEqual(amended.missing_checkout, 0)
		finally:
			frappe.db.rollback(save_point="test_bulk_corr_missing_out")

	def test_live_cancel_and_status_change_roundtrip_rolled_back(self):
		"""End-to-end check on a real Absent Attendance rolled back safely via savepoint."""
		sample_name = frappe.db.get_value(
			"Attendance",
			{"docstatus": 1, "status": "Absent", "leave_application": ["in", ["", None]]},
			"name",
		)
		if not sample_name:
			return
		frappe.db.savepoint("test_bulk_corr_e2e")
		try:
			preview = svc.preview_bulk_correction(attendance_names=[sample_name])
			self.assertEqual(preview["count"], 1)

			res = svc.apply_bulk_correction(
				action=svc.ACTION_CHANGE_STATUS,
				reason="Uji koreksi massal",
				attendance_names=[sample_name],
				new_status="Present",
				clear_penalties=1,
			)
			self.assertEqual(res["processed"], 1)
			self.assertEqual(res["errors"], 0)
			self.assertEqual(frappe.db.get_value("Attendance", sample_name, "docstatus"), 2)
			amended = frappe.db.get_value(
				"Attendance", {"amended_from": sample_name, "docstatus": 1}, ["name", "status"], as_dict=True
			)
			self.assertIsNotNone(amended)
			self.assertEqual(amended.status, "Present")
		finally:
			frappe.db.rollback(save_point="test_bulk_corr_e2e")
