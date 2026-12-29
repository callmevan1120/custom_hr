import datetime
import unittest
from unittest.mock import MagicMock, patch

import frappe

from custom_hr.overrides.employee_checkin import CustomEmployeeCheckin
from custom_hr.services import offshift_attendance as svc


class _FakeAttendanceDoc:
	def __init__(self, payload):
		self.payload = dict(payload)
		self.name = "HR-ATT-OFFSHIFT-001"
		self.inserted = False
		self.submitted = False

	def insert(self, ignore_permissions=False):
		self.inserted = True
		self.ignore_permissions = ignore_permissions
		return self

	def submit(self):
		self.submitted = True
		return self


class TestOffshiftAttendance(unittest.TestCase):
	def test_in_and_out_creates_present_attendance_with_full_overtime_hours(self):
		emp = frappe._dict(name="EMP-01", company="ROPI", department="IT - ROPI", outlet=None, status="Active")
		logs = [
			frappe._dict(name="CKIN-1", employee="EMP-01", log_type="IN", time=datetime.datetime(2026, 12, 12, 9, 0)),
			frappe._dict(name="CKIN-2", employee="EMP-01", log_type="OUT", time=datetime.datetime(2026, 12, 12, 13, 30)),
		]
		created_docs = []

		def fake_get_doc(payload):
			doc = _FakeAttendanceDoc(payload)
			created_docs.append(doc)
			return doc

		with (
			patch.object(frappe.db, "get_value", return_value=emp),
			patch.object(svc, "_offshift_day_logs", return_value=logs),
			patch.object(frappe, "get_all", return_value=[]),
			patch.object(frappe.db, "sql", return_value=[]),
			patch.object(frappe, "get_doc", side_effect=fake_get_doc),
			patch.object(frappe.db, "set_value") as mock_set_value,
		):
			res = svc.process_offshift_attendance("EMP-01", "2026-12-12")

		self.assertEqual(res, {"status": "created", "attendance": "HR-ATT-OFFSHIFT-001", "working_hours": 4.5})
		self.assertEqual(len(created_docs), 1)
		doc = created_docs[0]
		self.assertTrue(doc.inserted and doc.submitted)
		self.assertEqual(doc.payload["status"], "Present")
		self.assertIsNone(doc.payload["shift"])
		self.assertEqual(doc.payload["working_hours"], 4.5)
		self.assertEqual(doc.payload["standard_working_hours"], 0.0)
		self.assertEqual(doc.payload["actual_overtime_duration"], 4.5)
		self.assertEqual(doc.payload["late_entry"], 0)
		self.assertEqual(doc.payload["early_exit"], 0)
		self.assertEqual(doc.payload["missing_checkout"], 0)
		self.assertEqual(doc.payload["attendance_source"], "Department")
		self.assertEqual(doc.payload["source_checkin"], "CKIN-1")
		self.assertEqual(doc.payload["source_checkout"], "CKIN-2")
		self.assertEqual(mock_set_value.call_count, 2)
		mock_set_value.assert_any_call("Employee Checkin", "CKIN-1", "attendance", "HR-ATT-OFFSHIFT-001", update_modified=False)
		mock_set_value.assert_any_call("Employee Checkin", "CKIN-2", "attendance", "HR-ATT-OFFSHIFT-001", update_modified=False)

	def test_in_only_is_skipped_without_creating_attendance(self):
		emp = frappe._dict(name="EMP-01", company="ROPI", department="IT - ROPI", outlet=None, status="Active")
		logs = [
			frappe._dict(name="CKIN-1", employee="EMP-01", log_type="IN", time=datetime.datetime(2026, 12, 12, 9, 0)),
		]
		with (
			patch.object(frappe.db, "get_value", return_value=emp),
			patch.object(svc, "_offshift_day_logs", return_value=logs),
			patch.object(frappe, "get_doc") as mock_get_doc,
		):
			res = svc.process_offshift_attendance("EMP-01", "2026-12-12")

		self.assertEqual(res, {"status": "skipped", "reason": "incomplete_pair"})
		mock_get_doc.assert_not_called()

	def test_existing_submitted_attendance_is_not_overwritten(self):
		emp = frappe._dict(name="EMP-01", company="ROPI", department="IT - ROPI", outlet=None, status="Active")
		logs = [
			frappe._dict(name="CKIN-1", employee="EMP-01", log_type="IN", time=datetime.datetime(2026, 12, 12, 9, 0)),
			frappe._dict(name="CKIN-2", employee="EMP-01", log_type="OUT", time=datetime.datetime(2026, 12, 12, 13, 0)),
		]
		existing = [frappe._dict(name="HR-ATT-EXISTING", docstatus=1, status="Present", modify_half_day_status=0)]
		with (
			patch.object(frappe.db, "get_value", return_value=emp),
			patch.object(svc, "_offshift_day_logs", return_value=logs),
			patch.object(frappe, "get_all", return_value=existing),
			patch.object(frappe, "get_doc") as mock_get_doc,
		):
			res = svc.process_offshift_attendance("EMP-01", "2026-12-12")

		self.assertEqual(res, {"status": "skipped", "reason": "attendance_exists", "attendance": "HR-ATT-EXISTING"})
		mock_get_doc.assert_not_called()

	def test_modifiable_half_day_attendance_is_updated_and_linked(self):
		emp = frappe._dict(name="EMP-01", company="ROPI", department="IT - ROPI", outlet=None, status="Active")
		logs = [
			frappe._dict(name="CKIN-1", employee="EMP-01", log_type="IN", time=datetime.datetime(2026, 12, 12, 9, 0)),
			frappe._dict(name="CKIN-2", employee="EMP-01", log_type="OUT", time=datetime.datetime(2026, 12, 12, 13, 0)),
		]
		existing = [frappe._dict(name="HR-ATT-HALF", docstatus=1, status="Half Day", modify_half_day_status=1)]
		with (
			patch.object(frappe.db, "get_value", return_value=emp),
			patch.object(svc, "_offshift_day_logs", return_value=logs),
			patch.object(frappe, "get_all", return_value=existing),
			patch.object(frappe.db, "set_value") as mock_set_value,
			patch.object(svc, "stamp_employee_date") as mock_stamp,
		):
			res = svc.process_offshift_attendance("EMP-01", "2026-12-12")

		self.assertEqual(res, {"status": "updated", "attendance": "HR-ATT-HALF", "working_hours": 4.0})
		mock_stamp.assert_called_once_with("EMP-01", datetime.date(2026, 12, 12))
		self.assertEqual(mock_set_value.call_count, 3)

	def test_queue_realtime_attendance_enqueues_offshift_on_checkout_without_shift(self):
		doc = MagicMock(spec=CustomEmployeeCheckin)
		doc.log_type = "OUT"
		doc.skip_auto_attendance = 0
		doc.shift = None
		doc.employee = "EMP-01"
		doc.time = "2026-12-12 14:00:00"
		doc.get = lambda key, default=None: None

		with patch.object(frappe, "enqueue") as mock_enqueue:
			CustomEmployeeCheckin.queue_realtime_attendance(doc)

		mock_enqueue.assert_called_once_with(
			"custom_hr.services.offshift_attendance.process_offshift_attendance",
			queue="short",
			enqueue_after_commit=True,
			employee="EMP-01",
			work_date="2026-12-12",
		)

	def test_queue_realtime_attendance_skips_outlet_without_shift_and_in_logs(self):
		outlet_doc = MagicMock(spec=CustomEmployeeCheckin)
		outlet_doc.log_type = "OUT"
		outlet_doc.skip_auto_attendance = 0
		outlet_doc.shift = None
		outlet_doc.get = lambda key, default=None: "Outlet" if key == "attendance_source" else default

		in_doc = MagicMock(spec=CustomEmployeeCheckin)
		in_doc.log_type = "IN"
		in_doc.skip_auto_attendance = 0
		in_doc.shift = None
		in_doc.get = lambda key, default=None: None

		with patch.object(frappe, "enqueue") as mock_enqueue:
			CustomEmployeeCheckin.queue_realtime_attendance(outlet_doc)
			CustomEmployeeCheckin.queue_realtime_attendance(in_doc)

		mock_enqueue.assert_not_called()

	def test_cancelled_non_leave_attendance_is_not_resurrected_and_skips_logs(self):
		emp = frappe._dict(name="EMP-01", company="ROPI", department="IT - ROPI", outlet=None, status="Active")
		logs = [
			frappe._dict(name="CKIN-1", employee="EMP-01", log_type="IN", time=datetime.datetime(2026, 12, 12, 9, 0)),
			frappe._dict(name="CKIN-2", employee="EMP-01", log_type="OUT", time=datetime.datetime(2026, 12, 12, 13, 0)),
		]
		with (
			patch.object(frappe.db, "get_value", return_value=emp),
			patch.object(svc, "_offshift_day_logs", return_value=logs),
			patch.object(frappe, "get_all", return_value=[]),
			patch.object(frappe.db, "sql", return_value=[("HR-ATT-CANCELLED",)]),
			patch.object(frappe, "get_doc") as mock_get_doc,
			patch.object(frappe.db, "set_value") as mock_set_value,
		):
			res = svc.process_offshift_attendance("EMP-01", "2026-12-12")

		self.assertEqual(res, {"status": "skipped", "reason": "cancelled_attendance", "attendance": "HR-ATT-CANCELLED"})
		mock_get_doc.assert_not_called()
		mock_set_value.assert_any_call("Employee Checkin", "CKIN-1", "skip_auto_attendance", 1, update_modified=False)
		mock_set_value.assert_any_call("Employee Checkin", "CKIN-2", "skip_auto_attendance", 1, update_modified=False)

	def test_backfill_api_checks_hr_role_and_date_range(self):
		with patch.dict(frappe.session, {"user": "staff@example.com"}), patch.object(
			frappe, "get_roles", return_value=["Employee"]
		):
			with self.assertRaises(frappe.PermissionError):
				svc.backfill_offshift_attendances()

		with patch.dict(frappe.session, {"user": "hr@example.com"}), patch.object(
			frappe, "get_roles", return_value=["HR Manager"]
		):
			with self.assertRaises(frappe.ValidationError):
				svc.backfill_offshift_attendances(from_date="2026-12-10", to_date="2026-12-01")

	def test_find_pending_offshift_pairs_uses_sargable_indexed_predicates(self):
		with patch.object(frappe.db, "sql", return_value=[]) as sql:
			svc.find_pending_offshift_pairs(from_date="2026-12-01", to_date="2026-12-15", employee="EMP-01")
		query, params = sql.call_args.args[0], sql.call_args.args[1]
		where_part = query.split("WHERE", 1)[1].split("GROUP BY", 1)[0]
		self.assertNotIn("IFNULL(", where_part)
		self.assertNotIn("DATE(time)", where_part)
		self.assertIn("attendance IS NULL OR attendance = ''", where_part)
		self.assertIn("skip_auto_attendance = 0", where_part)
		self.assertEqual(params.from_dt, datetime.datetime(2026, 12, 1, 0, 0))
		self.assertEqual(params.to_dt_exclusive, datetime.datetime(2026, 12, 16, 0, 0))
