import datetime
import unittest
from unittest.mock import patch

import frappe

from custom_hr.services import attendance_grooming as svc


class TestAttendanceGroomingSync(unittest.TestCase):
	def test_fill_attendance_grooming_populates_and_clears(self):
		doc = frappe._dict(employee="EMP-1", attendance_date="2026-12-09")
		check = frappe._dict(
			name="GRM-EMP-1-2026-12-09",
			review_status="Sesuai",
			nail_review_status="Tidak Sesuai",
		)
		with patch.object(svc, "_has_columns", return_value=True), patch.object(
			svc, "_lookup_check", return_value=check
		):
			svc.fill_attendance_grooming(doc)

		self.assertEqual(doc.grooming_check, "GRM-EMP-1-2026-12-09")
		self.assertEqual(doc.grooming_review_status, "Sesuai")
		self.assertEqual(doc.nail_review_status, "Tidak Sesuai")

		with patch.object(svc, "_has_columns", return_value=True), patch.object(
			svc, "_lookup_check", return_value=None
		):
			svc.fill_attendance_grooming(doc)

		self.assertIsNone(doc.grooming_check)
		self.assertIsNone(doc.grooming_review_status)
		self.assertIsNone(doc.nail_review_status)

	def test_stamp_grooming_attendances_updates_only_changed_rows(self):
		attendances = [
			frappe._dict(
				name="ATT-1",
				grooming_check=None,
				grooming_review_status=None,
				nail_review_status=None,
			),
			frappe._dict(
				name="ATT-2",
				grooming_check="GRM-1",
				grooming_review_status="Tidak Sesuai",
				nail_review_status="Sesuai",
			),
		]
		check = frappe._dict(
			name="GRM-1",
			review_status="Tidak Sesuai",
			nail_review_status="Sesuai",
		)
		with (
			patch.object(svc, "_has_columns", return_value=True),
			patch.object(frappe, "get_all", return_value=attendances),
			patch.object(svc, "_lookup_check", return_value=check),
			patch.object(frappe.db, "set_value") as mock_set_value,
		):
			svc.stamp_grooming_attendances(frappe._dict(name="GRM-1", employee="EMP-1", grooming_date="2026-12-09"))

		mock_set_value.assert_called_once_with(
			"Attendance",
			"ATT-1",
			{
				"grooming_check": "GRM-1",
				"grooming_review_status": "Tidak Sesuai",
				"nail_review_status": "Sesuai",
			},
			update_modified=False,
		)

	def test_clear_grooming_attendances_unlinks_cancelled_and_clears_active(self):
		linked = [
			frappe._dict(name="ATT-ACTIVE", docstatus=1),
			frappe._dict(name="ATT-CANCELLED", docstatus=2),
		]
		with (
			patch.object(svc, "_has_columns", return_value=True),
			patch.object(svc, "stamp_employee_date") as mock_stamp,
			patch.object(frappe, "get_all", return_value=linked),
			patch.object(frappe.db, "set_value") as mock_set_value,
		):
			svc.clear_grooming_attendances(
				frappe._dict(name="GRM-DEL", employee="EMP-1", grooming_date=datetime.date(2026, 12, 9))
			)

		mock_stamp.assert_called_once_with("EMP-1", datetime.date(2026, 12, 9), exclude_name="GRM-DEL")
		self.assertEqual(mock_set_value.call_count, 2)
		mock_set_value.assert_any_call(
			"Attendance",
			"ATT-ACTIVE",
			{"grooming_check": None, "grooming_review_status": None, "nail_review_status": None},
			update_modified=False,
		)
		mock_set_value.assert_any_call(
			"Attendance",
			"ATT-CANCELLED",
			"grooming_check",
			None,
			update_modified=False,
		)

	def test_sync_existing_attendances_backfills_matching_rows(self):
		checks = [
			frappe._dict(
				name="GRM-1",
				employee="EMP-1",
				grooming_date=datetime.date(2026, 12, 9),
				review_status="Sesuai",
				nail_review_status="Menunggu",
			)
		]
		attendances = [
			frappe._dict(
				name="ATT-1",
				employee="EMP-1",
				attendance_date=datetime.date(2026, 12, 9),
				grooming_check=None,
				grooming_review_status=None,
				nail_review_status=None,
			)
		]
		with (
			patch.object(svc, "_has_columns", return_value=True),
			patch.object(frappe.db, "exists", return_value=True),
			patch.object(frappe, "get_all", side_effect=[checks, attendances]),
			patch.object(frappe.db, "set_value") as mock_set_value,
		):
			updated = svc.sync_existing_attendances()

		self.assertEqual(updated, 1)
		mock_set_value.assert_called_once_with(
			"Attendance",
			"ATT-1",
			{
				"grooming_check": "GRM-1",
				"grooming_review_status": "Sesuai",
				"nail_review_status": "Menunggu",
			},
			update_modified=False,
		)
