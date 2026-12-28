# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

import datetime
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import frappe

from custom_hr.api.user_activity import _csv_safe, _fetch_audit_events, filter_and_summarize_events
from custom_hr.hrm.doctype.hrm_user_activity_log.hrm_user_activity_log import (
	compute_integrity_hash,
	enrich_diagnostic_fields,
	format_breadcrumbs_text,
	parse_device_from_ua,
	verify_integrity_hash,
)
from custom_hr.services.user_activity import (
	build_summary,
	classify_activity,
	detect_source,
	explain_activity,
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

		# Read-only RPCs sent over POST by PWA/Desk must be skipped on HTTP 200
		for noisy in (
			"hrms.api.get_current_user_info",
			"hrms.api.get_workflow",
			"hrms.api.are_push_notifications_enabled",
			"frappe.client.get_doc_permissions",
			"frappe.desk.query_report.run",
			"frappe.desk.query_report.get_script",
			"frappe.model.workflow.get_transitions",
			"frappe.model.workflow.can_cancel_document",
			"custom_hr.api.get_employee_checkin_gallery",
			"custom_hr.api.roster.list_outlets",
			"custom_hr.services.payroll_access.payroll_company_query",
			"custom_hr.api.payroll_match.compare",
		):
			with self.subTest(noisy=noisy):
				self.assertFalse(should_capture_request("POST", f"/api/method/{noisy}", noisy, 200))
				# Any read RPC returning HTTP >= 400 is still captured!
				self.assertTrue(should_capture_request("POST", f"/api/method/{noisy}", noisy, 500))

		# Real write actions, auth, exports, and REST mutations remain captured
		for important in (
			("POST", "/api/method/login", "login", 200),
			("POST", "/api/method/logout", "logout", 200),
			("POST", "/api/method/custom_hr.api.face.face_checkin", "custom_hr.api.face.face_checkin", 200),
			("POST", "/api/method/custom_hr.api.checkin.submit_checkin", "custom_hr.api.checkin.submit_checkin", 200),
			("POST", "/api/method/custom_hr.api.leave.create_leave_with_attachments", "custom_hr.api.leave.create_leave_with_attachments", 200),
			("POST", "/api/method/custom_hr.api.leave_calendar.decide_approval", "custom_hr.api.leave_calendar.decide_approval", 200),
			("POST", "/api/method/frappe.model.workflow.apply_workflow", "frappe.model.workflow.apply_workflow", 200),
			("POST", "/api/method/frappe.desk.form.save.savedocs", "frappe.desk.form.save.savedocs", 200),
			("POST", "/api/resource/Leave Application", "resource:Leave Application", 200),
			("GET", "/api/method/custom_hr.api.checkin.get_checkin_context", "custom_hr.api.checkin.get_checkin_context", 403),
			("POST", "/api/method/frappe.desk.form.save.savedocs", "frappe.desk.form.save.savedocs", 417),
			("GET", "/api/method/custom_hr.api.checkin.validate_checkin_location", "custom_hr.api.checkin.validate_checkin_location", 200),
			("GET", "/api/method/custom_hr.services.rekap_lembur.export_rekap_lembur_excel", "custom_hr.services.rekap_lembur.export_rekap_lembur_excel", 200),
		):
			with self.subTest(important=important):
				self.assertTrue(should_capture_request(*important))

	def test_after_request_skips_valid_location_check_but_logs_rejected_location(self):
		from custom_hr.services import user_activity as ua

		req = SimpleNamespace(
			path="/api/method/custom_hr.api.checkin.validate_checkin_location",
			method="GET",
			headers={"Referer": "https://hr.example.com/hrms/home", "User-Agent": "Chrome/125"},
			after_response=None,
		)
		ok_resp = _FakeResponse({"message": {"valid": True, "distance": 4.2}}, status_code=200)
		bad_resp = _FakeResponse({"message": {"valid": False, "reason": "Diluar radius"}}, status_code=200)

		with (
			patch.object(ua, "_table_ready", return_value=True),
			patch.object(ua, "record_activity_entry") as recorder,
			patch.object(ua, "_resolve_employee_for_user", return_value=("EMP-1", "Budi")),
		):
			ua.after_request(response=ok_resp, request=req)
			recorder.assert_not_called()

			ua.after_request(response=bad_resp, request=req)
			recorder.assert_called_once()
			entry = recorder.call_args.args[0]
			self.assertEqual(entry["level"], "Warning")
			self.assertEqual(entry["category"], "Location")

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

	def test_integrity_hash_normalizes_event_time_and_verifies_roundtrip(self):
		dt = datetime.datetime(2026, 12, 10, 8, 15, 22, 987654)
		row_from_dt = {
			"event_time": dt,
			"user": "emp@example.com",
			"source": "Mobile PWA",
			"category": "Attendance",
			"level": "Error",
			"action": "client.non_json_response",
			"http_status": 200,
			"reference_doctype": "Employee",
			"reference_name": "HR-EMP-001",
			"summary": "Non-JSON 200",
			"error_message": "HTML returned",
			"request_payload": "",
		}
		h = compute_integrity_hash(row_from_dt)
		row_exported = {**row_from_dt, "event_time": "2026-12-10 08:15:22", "integrity_hash": h}
		self.assertTrue(verify_integrity_hash(row_exported))
		self.assertFalse(verify_integrity_hash({**row_exported, "summary": "Tampered"}))

	def test_csv_safe_neutralizes_formula_injection(self):
		self.assertEqual(_csv_safe("=SUM(A1:A2)"), "'=SUM(A1:A2)")
		self.assertEqual(_csv_safe("+cmd|' /C calc'!A0"), "'+cmd|' /C calc'!A0")
		self.assertEqual(_csv_safe("-1+1"), "'-1+1")
		self.assertEqual(_csv_safe("@mention"), "'@mention")
		self.assertEqual(_csv_safe("Normal text"), "Normal text")
		self.assertEqual(_csv_safe(404), 404)

	def test_fetch_audit_events_pushes_filters_into_sql_query(self):
		captured = {}

		def fake_get_all(doctype, filters=None, or_filters=None, fields=None, order_by=None, limit_page_length=None):
			captured["filters"] = filters
			captured["limit"] = limit_page_length
			return []

		subject = {"user": "emp@example.com", "employee": None}
		with patch.object(frappe.db, "table_exists", return_value=True), patch.object(
			frappe, "get_all", side_effect=fake_get_all
		):
			rows, truncated = _fetch_audit_events(
				subject,
				"2026-12-01 00:00:00",
				"2026-12-10 23:59:59",
				category="Attendance",
				source="Mobile PWA",
				only_errors=True,
			)

		self.assertEqual(rows, [])
		self.assertFalse(truncated)
		self.assertEqual(captured["filters"]["category"], "Attendance")
		self.assertEqual(captured["filters"]["source"], "Mobile PWA")
		self.assertEqual(captured["filters"]["level"], ["in", ["Error", "Warning"]])

	def test_search_matches_request_path_and_client_session_id(self):
		events = [
			{
				"event_time": "2026-12-10 08:00:00",
				"level": "Error",
				"category": "Attendance",
				"source": "Mobile PWA",
				"stream": "audit",
				"http_method": "GET",
				"summary": "Failed to fetch",
				"action": "client.network_error",
				"detail": {
					"request_path": "/api/method/custom_hr.api.checkin.get_checkin_context",
					"client_metadata": {"client_session_id": "cs_deadbeef1234", "route": "/hrms/home"},
				},
			}
		]
		by_path, _ = filter_and_summarize_events(events, search="get_checkin_context")
		by_sid, _ = filter_and_summarize_events(events, search="cs_deadbeef1234")
		self.assertEqual(len(by_path), 1)
		self.assertEqual(len(by_sid), 1)

	def test_parse_device_from_ua_labels_common_clients(self):
		self.assertEqual(
			parse_device_from_ua("Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1"),
			"iOS Safari",
		)
		self.assertEqual(
			parse_device_from_ua("Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/125.0.0.0 Mobile Safari/537.36"),
			"Android Chrome",
		)
		self.assertEqual(
			parse_device_from_ua("Mozilla/5.0 (Linux; Android 13; SM-A546E; wv) AppleWebKit/537.36 Chrome/120.0.0.0 Mobile Safari/537.36"),
			"Android WebView",
		)
		self.assertEqual(
			parse_device_from_ua("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36"),
			"Windows Chrome",
		)
		self.assertEqual(parse_device_from_ua("curl/8.5.0"), "curl / API")

	def test_enrich_diagnostic_fields_populates_from_client_metadata_and_ua_fallback(self):
		doc = frappe._dict(
			{
				"user_agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1",
				"client_metadata": json.dumps(
					{
						"client_session_id": "cs_abc12345",
						"route": "/hrms/home",
						"device": "iOS Safari (PWA)",
						"viewport": "390x844",
						"visibility": "visible",
						"ms_since_visible": 420,
						"online": False,
						"network": {"effective_type": "4g"},
						"content_type": "text/html; charset=utf-8",
						"redirected": True,
						"final_url": "https://hr.example.com/login",
						"body_preview": "<!DOCTYPE html><title>Login</title>",
						"breadcrumbs": [
							{"at": "08:00:01", "type": "nav", "detail": "/hrms/home"},
							{"at": "08:00:02", "type": "api", "detail": "GET get_checkin_context -> 200"},
						],
					}
				),
				"response_summary": "",
			}
		)
		enrich_diagnostic_fields(doc)
		self.assertEqual(doc.client_session_id, "cs_abc12345")
		self.assertEqual(doc.client_route, "/hrms/home")
		self.assertIn("iOS Safari (PWA)", doc.device_info)
		self.assertIn("390x844", doc.device_info)
		self.assertIn("offline", doc.device_info)
		self.assertIn("4g", doc.device_info)
		self.assertIn("content-type: text/html", doc.response_preview)
		self.assertIn("redirected -> https://hr.example.com/login", doc.response_preview)
		self.assertIn("<!DOCTYPE html>", doc.response_preview)
		self.assertIn("[08:00:01] nav: /hrms/home", doc.breadcrumbs)

		# Pure server-side log with only User-Agent and response_summary
		server_doc = frappe._dict(
			{
				"user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0.0.0 Safari/537.36",
				"client_metadata": "",
				"response_summary": json.dumps({"message": "Diluar radius outlet"}),
			}
		)
		enrich_diagnostic_fields(server_doc)
		self.assertEqual(server_doc.device_info, "Windows Chrome")
		self.assertEqual(server_doc.response_preview, "Diluar radius outlet")
		self.assertEqual(format_breadcrumbs_text([]), "")

	def test_explain_activity_translates_common_errors_and_context_to_plain_indonesian(self):
		radius_ev = {
			"level": "Error",
			"category": "Location",
			"source": "Android",
			"action": "custom_hr.api.checkin.submit_checkin",
			"http_status": 417,
			"error_type": "CheckinRadiusExceededError",
			"error_message": "Diluar radius outlet (180m)",
			"detail": {"client_route": "/hrms/home", "request_payload": {"log_type": "IN"}},
		}
		p_radius = explain_activity(radius_ev)
		self.assertIn("luar area", p_radius["what"].lower())
		self.assertIn("Check-in (Masuk)", p_radius["when_doing"])
		self.assertIn("Halaman Utama", p_radius["when_doing"])
		self.assertIn("180m", p_radius["problem"])
		self.assertTrue(p_radius["hint"])
		self.assertEqual(p_radius["source_label"], "Aplikasi Android")

		face_ev = {
			"level": "Error",
			"category": "Face",
			"source": "Mobile PWA",
			"action": "custom_hr.api.face.face_checkin",
			"http_status": 417,
			"error_message": "Wajah tidak cocok (score 0.68)",
		}
		p_face = explain_activity(face_ev)
		self.assertIn("Verifikasi wajah gagal", p_face["what"])
		self.assertIn("Reset Face", p_face["hint"])

		tb_ev = {
			"event_time": "2026-12-09 09:03:50",
			"level": "Error",
			"category": "System",
			"stream": "error_log",
			"action": "Anda harus berada dalam radius 100.0 meter dari Outlet A",
			"http_status": 500,
			"error_type": "ServerException",
			"error_message": (
				"Traceback with variables (most recent call last):\n"
				'  File "apps/frappe/frappe/app.py", line 133, in application\n'
				"    request = <Request 'http://localhost/api/method/custom_hr.api.checkin.validate_checkin_location' [POST]>\n"
				"hrms.hr.doctype.employee_checkin.employee_checkin.CheckinRadiusExceededError: Anda harus berada dalam radius 100.0 meter dari Outlet A"
			),
		}
		p_tb = explain_activity(tb_ev)
		self.assertEqual(p_tb["when_at"], "09 Des 2026, pukul 09:03:50")
		self.assertIn("mengecek lokasi GPS", p_tb["when_doing"])
		self.assertNotIn("apps/frappe/frappe/app.py", p_tb["problem"])
		self.assertIn("radius 100.0 meter", p_tb["problem"])

		unlinked_ev = {
			"level": "Error",
			"stream": "error_log",
			"action": "'NoneType' object has no attribute 'get'",
			"error_message": (
				"Traceback with variables (most recent call last):\n"
				"      cmd = 'custom_hr.api.checkin.get_checkin_context'\n"
				'  File "apps/hrms/hrms/api/__init__.py", line 93, in get_current_employee\n'
				'    employee = get_current_employee_info().get("name")\n'
				"builtins.AttributeError: 'NoneType' object has no attribute 'get'"
			),
		}
		p_unlinked = explain_activity(unlinked_ev)
		self.assertIn("belum terhubung", p_unlinked["what"].lower())
		self.assertIn("jadwal dan status absen", p_unlinked["when_doing"])

		wf_comment = {
			"level": "Info",
			"stream": "comment",
			"action": "comment:Workflow",
			"reference_doctype": "Leave Application",
			"reference_name": "HR-LAP-001",
			"detail": {"comment_type": "Workflow"},
		}
		p_wf = explain_activity(wf_comment)
		self.assertIn("persetujuan", p_wf["what"])
		self.assertNotIn("data Data", p_wf["what"])

		ok_ev = {
			"level": "Info",
			"category": "Attendance",
			"source": "Mobile PWA",
			"action": "custom_hr.api.checkin.submit_checkin",
			"http_status": 200,
			"detail": {"request_payload": {"log_type": "OUT"}},
		}
		p_ok = explain_activity(ok_ev)
		self.assertTrue(p_ok["what"].startswith("Berhasil "))
		self.assertIn("Check-out (Pulang)", p_ok["when_doing"])
		self.assertEqual(p_ok["problem"], "")
		self.assertEqual(p_ok["hint"], "")

		filtered, _ = filter_and_summarize_events([radius_ev, ok_ev], search="luar area")
		self.assertEqual(len(filtered), 1)
		self.assertEqual(filtered[0]["action"], "custom_hr.api.checkin.submit_checkin")
		self.assertIn("plain", filtered[0])


if __name__ == "__main__":
	unittest.main()
