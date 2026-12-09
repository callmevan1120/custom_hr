# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from custom_hr.api.user_activity import filter_and_summarize_events
from custom_hr.hrm.doctype.hrm_user_activity_log.hrm_user_activity_log import compute_integrity_hash
from custom_hr.services.user_activity import (
	build_summary,
	classify_activity,
	detect_source,
	extract_action,
	extract_reference,
	extract_response_info,
	is_hrm_request,
	safe_json_dumps,
	sanitize_value,
	should_capture_request,
)


class _FakeResponse:
	def __init__(self, payload: dict, status_code: int = 200, content_type: str = "application/json"):
		self._raw = json.dumps(payload).encode("utf-8")
		self.status_code = status_code
		self.content_type = content_type

	def get_data(self):
		return self._raw


class TestUserActivityAudit(unittest.TestCase):
	def test_sanitize_redacts_secrets_and_binary_blobs(self):
		payload = {
			"usr": "user@example.com",
			"pwd": "super-secret-password",
			"api_token": "tok_123",
			"descriptor": [0.1, 0.2, 0.3],
			"face": "data:image/png;base64," + ("A" * 500),
			"photo": "B" * 300,
			"nested": {"authorization": "Bearer xyz", "note": "ok"},
		}
		cleaned = sanitize_value(payload)
		self.assertEqual(cleaned["usr"], "user@example.com")
		self.assertEqual(cleaned["pwd"], "[redacted]")
		self.assertEqual(cleaned["api_token"], "[redacted]")
		self.assertEqual(cleaned["descriptor"], "[redacted]")
		self.assertTrue(cleaned["face"].startswith("[redacted-binary:"))
		self.assertTrue(cleaned["photo"].startswith("[redacted-binary:"))
		self.assertEqual(cleaned["nested"]["authorization"], "[redacted]")
		self.assertEqual(cleaned["nested"]["note"], "ok")

	def test_safe_json_dumps_caps_large_payload(self):
		big = {f"k{i}": "x" * 1000 for i in range(40)}
		out = safe_json_dumps(big, max_bytes=1024)
		parsed = json.loads(out)
		self.assertTrue(parsed.get("truncated"))

	def test_should_capture_request_filters_noise_and_keeps_errors_and_mutations(self):
		self.assertFalse(should_capture_request("GET", "/assets/custom_hr/app.js", "", 200))
		self.assertFalse(should_capture_request("OPTIONS", "/api/method/login", "login", 200))
		self.assertFalse(should_capture_request("POST", "/api/method/frappe.desk.reportview.get", "frappe.desk.reportview.get", 200))
		self.assertFalse(should_capture_request("POST", "/api/method/custom_hr.api.user_activity.log_client_event", "custom_hr.api.user_activity.log_client_event", 200))
		self.assertFalse(should_capture_request("GET", "/api/method/custom_hr.api.user_activity.get_user_activity_timeline", "custom_hr.api.user_activity.get_user_activity_timeline", 200))

		self.assertTrue(should_capture_request("POST", "/api/method/custom_hr.api.face.face_checkin", "custom_hr.api.face.face_checkin", 200))
		self.assertTrue(should_capture_request("GET", "/api/method/custom_hr.api.checkin.get_checkin_context", "custom_hr.api.checkin.get_checkin_context", 403))
		self.assertTrue(should_capture_request("POST", "/api/method/frappe.desk.form.save.savedocs", "frappe.desk.form.save.savedocs", 417))
		self.assertTrue(should_capture_request("GET", "/api/method/custom_hr.api.checkin.validate_checkin_location", "custom_hr.api.checkin.validate_checkin_location", 200))

	def test_is_hrm_request_restricts_scope_to_hrm_and_hrms(self):
		hrm_dts = frozenset({"Employee", "Attendance", "Leave Application", "Salary Slip", "Overtime Request", "Grooming Check"})
		hrm_reps = frozenset({"Laporan Attendance", "Rekap PPh 21"})

		self.assertTrue(is_hrm_request("custom_hr.api.face.face_checkin", "/api/method/custom_hr.api.face.face_checkin", hrm_doctypes=hrm_dts, hrm_reports=hrm_reps))
		self.assertTrue(is_hrm_request("hrms.api.get_leave_balance_map", "/api/method/hrms.api.get_leave_balance_map", hrm_doctypes=hrm_dts, hrm_reports=hrm_reps))
		self.assertTrue(is_hrm_request("login", "/api/method/login", referer="https://hr.example.com/hrms/login", hrm_doctypes=hrm_dts, hrm_reports=hrm_reps))
		self.assertTrue(is_hrm_request("frappe.desk.form.save.savedocs", "/api/method/frappe.desk.form.save.savedocs", reference_doctype="Leave Application", hrm_doctypes=hrm_dts, hrm_reports=hrm_reps))
		self.assertTrue(is_hrm_request("frappe.desk.query_report.export_query", "/api/method/frappe.desk.query_report.export_query", form_dict={"report_name": "Rekap PPh 21"}, hrm_doctypes=hrm_dts, hrm_reports=hrm_reps))

		self.assertFalse(is_hrm_request("frappe.desk.form.save.savedocs", "/api/method/frappe.desk.form.save.savedocs", referer="https://hr.example.com/app/sales-invoice", reference_doctype="Sales Invoice", hrm_doctypes=hrm_dts, hrm_reports=hrm_reps))
		self.assertFalse(is_hrm_request("erpnext.stock.get_item_details.get_item_details", "/api/method/erpnext.stock.get_item_details.get_item_details", referer="https://hr.example.com/app/stock-entry", reference_doctype="Stock Entry", hrm_doctypes=hrm_dts, hrm_reports=hrm_reps))
		self.assertFalse(is_hrm_request("frappe.desk.query_report.export_query", "/api/method/frappe.desk.query_report.export_query", form_dict={"report_name": "General Ledger"}, hrm_doctypes=hrm_dts, hrm_reports=hrm_reps))

	def test_detect_source(self):
		self.assertEqual(detect_source("/api/method/x", "https://hr.example.com/hrms/home", "Mozilla/5.0 Android; wv)"), "Android")
		self.assertEqual(detect_source("/api/method/x", "https://hr.example.com/hrms/home", "Mozilla/5.0 Chrome/125"), "Mobile PWA")
		self.assertEqual(detect_source("/api/method/x", "https://hr.example.com/app/hrm", "Mozilla/5.0 Chrome/125"), "Desk")
		self.assertEqual(detect_source("/api/resource/Employee", "", "curl/8.0"), "API")
		self.assertEqual(detect_source("/api/method/x", "", "", explicit_source="Android"), "Android")

	def test_classify_activity_categories_and_levels(self):
		self.assertEqual(classify_activity("custom_hr.api.face.face_checkin", status_code=200), ("Face", "Info"))
		self.assertEqual(
			classify_activity(
				"custom_hr.api.checkin.validate_checkin_location",
				status_code=200,
				response_summary={"valid": False},
			),
			("Location", "Warning"),
		)
		self.assertEqual(
			classify_activity("custom_hr.api.face.face_checkin", status_code=417, error_type="ValidationError"),
			("Face", "Error"),
		)
		self.assertEqual(classify_activity("custom_hr.api.grooming.submit_grooming", status_code=200), ("Grooming", "Info"))
		self.assertEqual(classify_activity("custom_hr.api.payroll_bulk.create_payroll", status_code=500), ("Payroll", "Error"))

	def test_extract_response_reference_and_summary(self):
		resp = _FakeResponse(
			{
				"exc_type": "CheckinRadiusExceededError",
				"_server_messages": json.dumps([json.dumps({"message": "<b>Diluar radius outlet</b> (180m)"})]),
			},
			status_code=417,
		)
		info = extract_response_info(resp)
		self.assertEqual(info["error_type"], "CheckinRadiusExceededError")
		self.assertIn("Diluar radius outlet", info["error_message"])

		action = extract_action("/api/method/custom_hr.api.checkin.submit_checkin", {})
		ref_dt, ref_name = extract_reference(action, "/api/method/custom_hr.api.checkin.submit_checkin", {}, info)
		self.assertEqual(ref_dt, "Employee Checkin")
		self.assertEqual(ref_name, "")

		summary = build_summary(action, "POST", 417, ref_dt, ref_name, info)
		self.assertIn("submit_checkin", summary)
		self.assertIn("Diluar radius outlet", summary)

	def test_extract_reference_from_savedocs(self):
		form = {"doc": json.dumps({"doctype": "Leave Application", "name": "HR-LAP-0001"})}
		ref_dt, ref_name = extract_reference("frappe.desk.form.save.savedocs", "/api/method/frappe.desk.form.save.savedocs", form, {})
		self.assertEqual((ref_dt, ref_name), ("Leave Application", "HR-LAP-0001"))

	def test_integrity_hash_detects_tampering(self):
		base = {
			"event_time": "2026-12-09 21:00:00",
			"user": "emp@example.com",
			"source": "Mobile PWA",
			"category": "Face",
			"level": "Error",
			"action": "custom_hr.api.face.face_checkin",
			"http_status": 417,
			"reference_doctype": "Employee Checkin",
			"reference_name": "",
			"summary": "Wajah tidak cocok",
			"error_message": "Score 0.65 > 0.5",
			"request_payload": "{}",
		}
		h1 = compute_integrity_hash(base)
		h2 = compute_integrity_hash({**base, "summary": "Wajah cocok"})
		self.assertEqual(len(h1), 64)
		self.assertNotEqual(h1, h2)

	def test_filter_and_summarize_events(self):
		events = [
			{
				"event_time": "2026-12-09 08:00:00",
				"level": "Info",
				"category": "Attendance",
				"source": "Mobile PWA",
				"stream": "audit",
				"http_method": "POST",
				"summary": "Check-in berhasil",
				"action": "submit_checkin",
			},
			{
				"event_time": "2026-12-09 08:05:00",
				"level": "Error",
				"category": "Face",
				"source": "Android",
				"stream": "audit",
				"http_method": "CLIENT",
				"summary": "Face mismatch score 0.7",
				"action": "client.checkin_submit_failed",
				"trace_id": "abc-123",
			},
			{
				"event_time": "2026-12-09 08:10:00",
				"level": "Info",
				"category": "Communication",
				"source": "System",
				"stream": "email",
				"http_method": "",
				"summary": "Email Sent",
				"action": "email:Sent",
			},
		]
		filtered, summary = filter_and_summarize_events(events)
		self.assertEqual(filtered[0]["event_time"], "2026-12-09 08:10:00")
		self.assertEqual(summary["total"], 3)
		self.assertEqual(summary["error_count"], 1)
		self.assertEqual(summary["communication_count"], 1)
		self.assertEqual(summary["client_event_count"], 1)

		only_err, err_summary = filter_and_summarize_events(events, only_errors=True, search="abc-123")
		self.assertEqual(len(only_err), 1)
		self.assertEqual(err_summary["error_count"], 1)


if __name__ == "__main__":
	unittest.main()
