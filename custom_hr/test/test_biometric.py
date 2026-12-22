# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Unit and DB-rollback tests for Hikvision / Fingerspot Vivo biometric ingestion."""

from datetime import datetime
import io
import json
import unittest
from unittest.mock import MagicMock, patch

import frappe
from frappe.utils import get_datetime

from custom_hr.api import biometric
from custom_hr.overrides.employee_checkin import CustomEmployeeCheckin, process_shift_attendance_now
from custom_hr.services import department_shift


class FakeUploadedFile:
	def __init__(self, payload: bytes, filename: str = "event_log.json", mimetype: str = "application/json"):
		self._buf = io.BytesIO(payload)
		self.filename = filename
		self.mimetype = mimetype

	def read(self):
		return self._buf.read()


class FakeRequest:
	def __init__(self, *, form=None, files=None, headers=None, data: bytes = b""):
		self.form = form or {}
		self.files = files or {}
		self.headers = headers or {}
		self._data = data

	def get_data(self, as_text: bool = False):
		return self._data.decode("utf-8", errors="ignore") if as_text else self._data


class TestBiometricParsingAndAuth(unittest.TestCase):
	def test_parse_pull_and_push_produce_same_canonical_device_id(self):
		pull_raw = {
			"major": 5,
			"minor": 75,
			"time": "2026-12-16T07:25:25+07:00",
			"employeeNoString": "2500115",
			"serialNo": 1027,
			"name": "YESI RAHMAWATI",
		}
		push_raw = {
			"ipAddress": "192.168.3.180",
			"macAddress": "88:DE:39:68:5E:11",
			"dateTime": "2026-12-16T07:25:25+07:00",
			"eventType": "AccessControllerEvent",
			"AccessControllerEvent": {
				"deviceName": "Access Controller",
				"majorEventType": 5,
				"subEventType": 75,
				"employeeNoString": "2500115",
				"serialNo": 1027,
			},
		}

		pull_parsed, err1 = biometric.parse_hikvision_event(pull_raw, fallback_device_id="88:de:39:68:5e:11")
		push_parsed, err2 = biometric.parse_hikvision_event(push_raw)

		self.assertIsNone(err1)
		self.assertIsNone(err2)
		self.assertEqual(pull_parsed["device_id"], "hik:88de39685e11#1027")
		self.assertEqual(push_parsed["device_id"], "hik:88de39685e11#1027")
		self.assertEqual(pull_parsed["employee_device_id"], "2500115")
		self.assertEqual(push_parsed["employee_device_id"], "2500115")

	def test_non_attendance_and_camera_noise_events_are_ignored(self):
		# 104=distant/anti-spoof noise, 76=face fail, 39=fp fail, 21=door unlock, heartbeat
		samples = [
			{"major": 5, "minor": 104, "time": "2026-12-17T08:42:47+07:00", "employeeNoString": "2500115", "serialNo": 1326},
			{"major": 5, "minor": 76, "time": "2026-12-17T08:42:47+07:00", "serialNo": 15},
			{"major": 5, "minor": 39, "time": "2026-12-17T08:42:47+07:00", "serialNo": 16},
			{"major": 5, "minor": 21, "time": "2026-12-17T08:42:47+07:00", "serialNo": 964},
			{"eventType": "heartBeat", "dateTime": "2026-12-17T08:42:47+07:00"},
		]
		for sample in samples:
			parsed, reason = biometric.parse_hikvision_event(sample)
			self.assertIsNone(parsed, f"Expected sample to be ignored: {sample}")
			self.assertTrue(reason)

		# Valid card (1), fingerprint (38), face (75) all pass.
		for minor in (1, 38, 75):
			parsed, reason = biometric.parse_hikvision_event(
				{"major": 5, "minor": minor, "time": "2026-12-16T07:25:25+07:00", "employeeNoString": "2500115", "serialNo": minor}
			)
			self.assertIsNotNone(parsed)
			self.assertIsNone(reason)

	def test_sync_requires_hr_role(self):
		with patch.object(biometric, "_is_hr_user", return_value=False):
			with self.assertRaises(frappe.PermissionError):
				biometric.sync_hikvision_events(events=[])

	def test_webhook_push_fails_closed_without_valid_token_or_hr_session(self):
		with patch.object(biometric, "_is_hr_user", return_value=False), patch.dict(frappe.conf, {}, clear=False):
			frappe.conf.pop("biometric_webhook_token", None)
			with self.assertRaises(frappe.AuthenticationError):
				biometric.push(token="any-token")

		with patch.object(biometric, "_is_hr_user", return_value=False), patch.dict(
			frappe.conf, {"biometric_webhook_token": "secret-xyz"}, clear=False
		):
			with self.assertRaises(frappe.AuthenticationError):
				biometric.push(token="wrong-token")

	def test_webhook_extracts_multipart_file_or_form_and_header_token(self):
		body = json.dumps(
			{
				"macAddress": "88:de:39:68:5e:11",
				"dateTime": "2026-12-16T07:25:25+07:00",
				"eventType": "AccessControllerEvent",
				"AccessControllerEvent": {
					"majorEventType": 5,
					"subEventType": 75,
					"employeeNoString": "2500115",
					"serialNo": 9999,
				},
			}
		).encode("utf-8")

		fake_req = FakeRequest(
			files={"event_log": FakeUploadedFile(body), "Picture": FakeUploadedFile(b"\xff\xd8\xff", "snap.jpg", "image/jpeg")},
			headers={"X-Biometric-Token": "secret-xyz"},
		)

		with (
			patch.object(biometric, "_is_hr_user", return_value=False),
			patch.dict(frappe.conf, {"biometric_webhook_token": "secret-xyz"}, clear=False),
			patch.object(frappe, "request", fake_req, create=True),
			patch.object(biometric, "ingest_hikvision_event", return_value={"status": "created"}) as mock_ingest,
			patch.object(frappe, "set_user") as mock_set_user,
		):
			res = biometric.push()

		self.assertEqual(res, {"status": "created"})
		mock_ingest.assert_called_once()
		self.assertEqual(mock_ingest.call_args[0][0]["AccessControllerEvent"]["serialNo"], 9999)
		self.assertEqual(mock_set_user.call_args_list[0].args[0], "Administrator")

	def test_geofence_is_bypassed_only_for_server_flagged_biometric_checkin(self):
		doc = CustomEmployeeCheckin.__new__(CustomEmployeeCheckin)
		doc.flags = frappe._dict(from_biometric_device=True)
		with patch("custom_hr.overrides.employee_checkin.validate_outlet_geofence") as mock_outlet:
			doc.validate_distance_from_shift_location()
		mock_outlet.assert_not_called()

	def test_midday_biometric_out_does_not_queue_premature_attendance(self):
		doc = CustomEmployeeCheckin.__new__(CustomEmployeeCheckin)
		doc.flags = frappe._dict(from_biometric_device=True)
		doc.log_type = "OUT"
		doc.skip_auto_attendance = 0
		doc.attendance_source = "Department"
		doc.shift = "Senin - Kamis"
		doc.shift_end = "2026-12-16 16:30:00"
		doc.time = "2026-12-16 14:50:55"
		doc.employee = "EMP-TEST"
		doc.name = "CKIN-MID"

		with patch("frappe.enqueue") as mock_enqueue:
			doc.queue_realtime_attendance()
		mock_enqueue.assert_not_called()

		# Once at or after shift_end, realtime attendance enqueues normally.
		doc.time = "2026-12-16 16:30:28"
		with patch("frappe.enqueue") as mock_enqueue:
			doc.queue_realtime_attendance()
		mock_enqueue.assert_called_once()


class TestBiometricEndToEndDB(unittest.TestCase):
	"""Integration tests against real Frappe DB records, rolled back in tearDown."""

	def setUp(self):
		self.previous_user = frappe.session.user
		frappe.set_user("Administrator")
		frappe.db.rollback()
		self.orig_geo = frappe.db.get_single_value("HR Settings", "allow_geolocation_tracking")
		# Prevent internal Frappe/HRMS commits (e.g. set_single_value or auto-attendance) from
		# persisting test fixtures onto the development database.
		self._commit_patch = patch.object(frappe.db, "commit", lambda *a, **kw: None)
		self._commit_patch.start()
		self.addCleanup(self._commit_patch.stop)

		company = frappe.db.get_value("Company", {}, "name")
		self.assertTrue(company, "Expected at least one Company in site DB")
		self.company = company

		self.shift_name = "TEST-BIO-SHIFT-0730-1630"
		if not frappe.db.exists("Shift Type", self.shift_name):
			frappe.get_doc(
				{
					"doctype": "Shift Type",
					"name": self.shift_name,
					"start_time": "07:30:00",
					"end_time": "16:30:00",
					"begin_check_in_before_shift_start_time": 120,
					"allow_check_out_after_shift_end_time": 240,
					"determine_check_in_and_check_out": "Strictly based on Log Type in Employee Checkin",
					"working_hours_calculation_based_on": "First Check-in and Last Check-out",
					"enable_auto_attendance": 1,
					"process_attendance_after": "2026-12-01",
					"enable_late_entry_marking": 1,
					"enable_early_exit_marking": 1,
					"working_hours_threshold_for_half_day": 4,
					"working_hours_threshold_for_absent": 2,
				}
			).insert(ignore_permissions=True)

		self.loc_name = "TEST-BIO-LOC"
		if not frappe.db.exists("Shift Location", self.loc_name):
			frappe.get_doc(
				{
					"doctype": "Shift Location",
					"location_name": self.loc_name,
					"latitude": -7.7956,
					"longitude": 110.3695,
					"checkin_radius": 10,
				}
			).insert(ignore_permissions=True)

		self.dept = frappe.get_doc(
			{
				"doctype": "Department",
				"department_name": "TEST-BIO-DEPT",
				"company": self.company,
				"enable_auto_shift": 1,
				"auto_shift_transition_minutes": 30,
				"auto_shift_effective_from": "2026-12-01 00:00:00",
				"shift_locations": [{"shift_location": self.loc_name}],
				"auto_shifts": [{"shift_type": self.shift_name, "enabled": 1, "days": "Senin-Jumat"}],
			}
		).insert(ignore_permissions=True)

		self.emp = frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": "Biometric",
				"last_name": "Tester",
				"gender": frappe.db.get_value("Gender", {}, "name") or "Male",
				"date_of_birth": "1995-01-01",
				"date_of_joining": "2025-01-01",
				"company": self.company,
				"department": self.dept.name,
				"status": "Active",
				"attendance_device_id": "9900115",
			}
		).insert(ignore_permissions=True)

		# Enable strict geolocation tracking to verify biometric check-ins bypass GPS safely.
		frappe.db.set_single_value("HR Settings", "allow_geolocation_tracking", 1)

	def tearDown(self):
		frappe.db.rollback()
		frappe.set_user(self.previous_user)

	def test_out_of_order_batch_debounce_idempotency_and_midday_rescan_attendance(self):
		device_mac = "88:de:39:68:5e:11"
		# Deliberately out-of-order batch mirroring real Dinda/Ujang patterns from 2026-12-16:
		# - 07:19:08 IN (valid)
		# - 07:19:20 rapid double scan (debounced)
		# - 08:42:47 minor=104 camera noise (ignored)
		# - 14:50:55 mid-day door scan OUT (must not prematurely lock Attendance)
		# - 16:30:28 real checkout OUT (pairs to same Department shift)
		# - 16:30:51 rapid double scan (debounced)
		# - unmapped employee ID (skipped, must not fail batch)
		events = [
			{"major": 5, "minor": 75, "time": "2026-12-16T16:30:51+07:00", "employeeNoString": "9900115", "serialNo": 5006},
			{"major": 5, "minor": 75, "time": "2026-12-16T14:50:55+07:00", "employeeNoString": "9900115", "serialNo": 5004},
			{"major": 5, "minor": 75, "time": "2026-12-16T07:19:08+07:00", "employeeNoString": "9900115", "serialNo": 5001},
			{"major": 5, "minor": 104, "time": "2026-12-16T08:42:47+07:00", "employeeNoString": "9900115", "serialNo": 5003},
			{"major": 5, "minor": 38, "time": "2026-12-16T07:19:20+07:00", "employeeNoString": "9900115", "serialNo": 5002},
			{"major": 5, "minor": 75, "time": "2026-12-16T16:30:28+07:00", "employeeNoString": "9900115", "serialNo": 5005},
			{"major": 5, "minor": 75, "time": "2026-12-16T07:20:00+07:00", "employeeNoString": "UNKNOWN999", "serialNo": 5007},
		]

		with patch("frappe.enqueue") as mock_enqueue:
			res = biometric.sync_hikvision_events(events=events, device_id=device_mac)

		self.assertEqual(res["errors"], 0, res)
		self.assertEqual(res["created"], 3, res)  # 07:19 IN, 14:50 OUT, 16:30 OUT
		self.assertEqual(res["ignored"], 1, res)  # minor=104
		self.assertEqual(res["skipped"], 3, res)  # 2 debounced + 1 employee_not_found

		# Only the 16:30:28 OUT (after shift_end) should have queued realtime attendance, NOT 14:50:55.
		self.assertEqual(mock_enqueue.call_count, 1)

		checkins = frappe.get_all(
			"Employee Checkin",
			filters={"employee": self.emp.name},
			fields=["name", "time", "log_type", "shift", "attendance_source", "device_id"],
			order_by="time asc",
		)
		self.assertEqual([(str(c.time), c.log_type, c.shift, c.attendance_source) for c in checkins], [
			("2026-12-16 07:19:08", "IN", self.shift_name, "Department"),
			("2026-12-16 14:50:55", "OUT", self.shift_name, "Department"),
			("2026-12-16 16:30:28", "OUT", self.shift_name, "Department"),
		])

		# Run the queued realtime attendance processor and verify out_time uses 16:30:28 (no false early exit!).
		process_shift_attendance_now(self.shift_name, self.emp.name)
		att = frappe.db.get_value(
			"Attendance",
			{"employee": self.emp.name, "attendance_date": "2026-12-16", "docstatus": 1},
			["status", "in_time", "out_time", "early_exit", "late_entry"],
			as_dict=True,
		)
		self.assertIsNotNone(att)
		self.assertEqual(att.status, "Present")
		self.assertEqual(str(att.in_time), "2026-12-16 07:19:08")
		self.assertEqual(str(att.out_time), "2026-12-16 16:30:28")
		self.assertEqual(att.early_exit, 0)
		self.assertEqual(att.late_entry, 0)

		# Cross-channel idempotency: pushing the same event via webhook must skip as duplicate_event.
		push_payload = {
			"macAddress": device_mac,
			"dateTime": "2026-12-16T07:19:08+07:00",
			"eventType": "AccessControllerEvent",
			"AccessControllerEvent": {
				"majorEventType": 5,
				"subEventType": 75,
				"employeeNoString": "9900115",
				"serialNo": 5001,
			},
		}
		dup = biometric.ingest_hikvision_event(push_payload)
		self.assertEqual(dup["status"], "skipped")
		self.assertEqual(dup["reason"], "duplicate_event")

	def test_hybrid_mobile_in_then_biometric_out_and_overnight_shift(self):
		# Employee checked in via mobile/HR at 07:20 (with GPS), then checks out on biometric machine at 16:31.
		in_doc = frappe.get_doc(
			{
				"doctype": "Employee Checkin",
				"employee": self.emp.name,
				"time": "2026-12-17 07:20:00",
				"log_type": "IN",
				"latitude": -7.7956,
				"longitude": 110.3695,
			}
		).insert(ignore_permissions=True)
		self.assertEqual(in_doc.shift, self.shift_name)

		with patch("frappe.enqueue"):
			out_res = biometric.ingest_hikvision_event(
				{"major": 5, "minor": 75, "time": "2026-12-17T16:31:00+07:00", "employeeNoString": "9900115", "serialNo": 6001},
				device_id="88:de:39:68:5e:11",
			)
		self.assertEqual(out_res["status"], "created")
		self.assertEqual(out_res["log_type"], "OUT")

		# Next day overnight check: open IN at 22:00 with shift_actual_end next day -> 06:05 becomes OUT,
		# and once attendance is stamped on that IN, 21:55 starts a fresh IN.
		night_in = frappe.get_doc(
			{
				"doctype": "Employee Checkin",
				"employee": self.emp.name,
				"time": "2026-12-18 22:00:00",
				"log_type": "IN",
				"shift_actual_end": "2026-12-19 23:59:59",
			}
		)
		night_in.flags.ignore_validate = True
		night_in.flags.from_biometric_device = True
		night_in.insert(ignore_permissions=True)

		log_type_morning, reason1 = biometric.determine_log_type(self.emp.name, get_datetime("2026-12-19 06:05:00"))
		self.assertIsNone(reason1)
		self.assertEqual(log_type_morning, "OUT")

		# Simulate Attendance finalized on night_in; 21:55 next evening must start a new IN.
		frappe.db.set_value("Employee Checkin", night_in.name, "attendance", "HR-ATT-FAKE-NIGHT")
		log_type_next_night, reason2 = biometric.determine_log_type(self.emp.name, get_datetime("2026-12-19 21:55:00"))
		self.assertIsNone(reason2)
		self.assertEqual(log_type_next_night, "IN")
