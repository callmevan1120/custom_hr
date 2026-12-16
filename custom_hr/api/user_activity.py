# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

import csv
import hashlib
import io
import json
import re
from datetime import datetime

import frappe
from frappe import _
from frappe.utils import cint, date_diff, getdate, now_datetime, nowdate

from custom_hr.api import require_page_access
from custom_hr.hrm.doctype.hrm_user_activity_log.hrm_user_activity_log import verify_integrity_hash
from custom_hr.services.user_activity import (
	VALID_CATEGORIES,
	VALID_LEVELS,
	detect_source,
	explain_activity,
	get_hrm_doctypes,
	get_hrm_reports,
	record_activity_entry,
	safe_json_dumps,
)

PAGE_NAME = "user-activity-monitor"
MAX_SPAN_DAYS = 62
MAX_PER_STREAM = 400
MAX_EXPORT_ROWS = 2000
CLIENT_EVENT_LIMIT_PER_MIN = 60
HTML_RE = re.compile(r"<[^>]+>")


def _strip_html(value: str | None, limit: int = 300) -> str:
	text = re.sub(r"\s+", " ", HTML_RE.sub(" ", str(value or ""))).strip()
	return text[:limit]


def _parse_json_safe(raw) -> dict | list | str:
	if not raw:
		return {}
	if isinstance(raw, (dict, list)):
		return raw
	try:
		return json.loads(raw)
	except Exception:
		return str(raw)


def _format_ts(value) -> str:
	if not value:
		return ""
	if isinstance(value, datetime):
		return value.strftime("%Y-%m-%d %H:%M:%S")
	return str(value)[:19]


def _client_rate_limited(user: str) -> bool:
	minute_bucket = now_datetime().strftime("%Y%m%d%H%M")
	key = f"custom_hr:client_log_rate:{user}:{minute_bucket}"
	count = cint(frappe.cache.get_value(key))
	if count >= CLIENT_EVENT_LIMIT_PER_MIN:
		return True
	frappe.cache.set_value(key, count + 1, expires_in_sec=90)
	return False


@frappe.whitelist()
def log_client_event(
	action: str,
	category: str = "Client Error",
	level: str = "Warning",
	summary: str = "",
	error_type: str = "",
	error_message: str = "",
	reference_doctype: str = "",
	reference_name: str = "",
	request_id: str = "",
	source: str | None = None,
	metadata=None,
	http_status: int = 0,
	duration_ms: int = 0,
	request_path: str = "",
	trace_id: str = "",
	http_method: str = "CLIENT",
	client_timestamp: str = "",
) -> dict:
	user = frappe.session.user
	if not user or user == "Guest":
		frappe.throw(_("Login required"), frappe.PermissionError)
	if not frappe.db.table_exists("HRM User Activity Log"):
		return {"logged": False, "reason": "not_migrated"}
	if _client_rate_limited(user):
		return {"logged": False, "reason": "rate_limited"}

	clean_category = category if category in VALID_CATEGORIES else "Client Error"
	clean_level = level if level in VALID_LEVELS else "Warning"
	req = getattr(frappe.local, "request", None)
	headers = getattr(req, "headers", {}) or {}
	resolved_source = detect_source(
		path=getattr(req, "path", "") or "",
		referer=headers.get("Referer", ""),
		user_agent=headers.get("User-Agent", ""),
		explicit_source=source or headers.get("X-Custom-HR-Source"),
	)

	emp = frappe.db.get_value("Employee", {"user_id": user}, ["name", "employee_name"], as_dict=True) or {}
	parsed_meta = _parse_json_safe(metadata) if isinstance(metadata, str) else metadata
	if not isinstance(parsed_meta, dict):
		parsed_meta = {"raw": parsed_meta} if parsed_meta not in (None, "") else {}
	client_sid = (headers.get("X-Client-Session-Id") or "").strip()
	if client_sid and "client_session_id" not in parsed_meta:
		parsed_meta["client_session_id"] = client_sid[:80]
	if client_timestamp and "client_timestamp" not in parsed_meta:
		parsed_meta["client_timestamp"] = str(client_timestamp)[:40]

	clean_action = (action or "client.event").strip()[:140]
	clean_summary = (summary or error_message or clean_action).strip()[:300]
	clean_method = (str(http_method or "CLIENT").strip().upper() or "CLIENT")[:16]
	clean_path = (str(request_path or "").strip() or headers.get("Referer", "") or "")[:140]

	entry = {
		"event_time": now_datetime().replace(microsecond=0),
		"user": user,
		"employee": emp.get("name") or None,
		"employee_name": emp.get("employee_name") or "",
		"source": resolved_source,
		"category": clean_category,
		"level": clean_level,
		"action": clean_action,
		"http_method": clean_method,
		"http_status": max(0, cint(http_status)),
		"duration_ms": max(0, cint(duration_ms)),
		"request_path": clean_path,
		"reference_doctype": (reference_doctype or "")[:140],
		"reference_name": (reference_name or "")[:140],
		"trace_id": (trace_id or "")[:140],
		"request_id": (request_id or headers.get("X-Client-Request-Id") or "")[:140],
		"ip_address": (getattr(frappe.local, "request_ip", None) or headers.get("X-Forwarded-For", "").split(",")[0].strip())[:140],
		"user_agent": (headers.get("User-Agent", "") or "")[:500],
		"summary": clean_summary,
		"error_type": (error_type or "")[:140],
		"error_message": str(error_message or "")[:4000],
		"request_payload": "",
		"response_summary": "",
		"client_metadata": safe_json_dumps(parsed_meta),
	}
	name = record_activity_entry(entry, defer=False)
	return {"logged": True, "name": name}


def _resolve_subject(user: str | None, employee: str | None) -> dict:
	resolved_user = (user or "").strip() or None
	resolved_emp = (employee or "").strip() or None
	emp_doc = None
	if resolved_emp:
		emp_doc = frappe.db.get_value(
			"Employee",
			resolved_emp,
			["name", "employee_name", "user_id", "company_email", "personal_email", "cell_number"],
			as_dict=True,
		)
		if emp_doc and not resolved_user and emp_doc.get("user_id"):
			resolved_user = emp_doc["user_id"]
	elif resolved_user:
		emp_doc = frappe.db.get_value(
			"Employee",
			{"user_id": resolved_user},
			["name", "employee_name", "user_id", "company_email", "personal_email", "cell_number"],
			as_dict=True,
		)
		if emp_doc:
			resolved_emp = emp_doc["name"]

	emails = set()
	if resolved_user and "@" in resolved_user:
		emails.add(resolved_user.lower())
	if emp_doc:
		for field in ("user_id", "company_email", "personal_email"):
			val = (emp_doc.get(field) or "").strip()
			if val and "@" in val:
				emails.add(val.lower())

	return {
		"user": resolved_user,
		"employee": resolved_emp,
		"employee_name": (emp_doc or {}).get("employee_name") or "",
		"emails": sorted(emails),
		"phone": (emp_doc or {}).get("cell_number") or "",
	}


def _date_window(from_date: str | None, to_date: str | None) -> tuple[str, str, str, str]:
	start_d = getdate(from_date) if from_date else getdate(nowdate())
	end_d = getdate(to_date) if to_date else start_d
	if end_d < start_d:
		start_d, end_d = end_d, start_d
	if date_diff(end_d, start_d) > MAX_SPAN_DAYS:
		frappe.throw(_("Rentang tanggal maksimal {0} hari untuk menjaga performa monitoring.").format(MAX_SPAN_DAYS))
	return (
		start_d.strftime("%Y-%m-%d"),
		end_d.strftime("%Y-%m-%d"),
		f"{start_d.strftime('%Y-%m-%d')} 00:00:00",
		f"{end_d.strftime('%Y-%m-%d')} 23:59:59",
	)


def _fetch_audit_events(
	subject: dict,
	from_dt: str,
	to_dt: str,
	*,
	category: str | None = None,
	level: str | None = None,
	source: str | None = None,
	only_errors: bool = False,
) -> tuple[list[dict], bool]:
	if not frappe.db.table_exists("HRM User Activity Log"):
		return [], False
	filters = {"event_time": ["between", [from_dt, to_dt]]}
	if category:
		filters["category"] = category
	if level:
		filters["level"] = level
	elif only_errors:
		filters["level"] = ["in", ["Error", "Warning"]]
	if source:
		filters["source"] = source

	or_filters = None
	if subject["user"] and subject["employee"]:
		or_filters = {"user": subject["user"], "employee": subject["employee"]}
	elif subject["user"]:
		filters["user"] = subject["user"]
	elif subject["employee"]:
		filters["employee"] = subject["employee"]

	rows = frappe.get_all(
		"HRM User Activity Log",
		filters=filters,
		or_filters=or_filters,
		fields=[
			"name",
			"event_time",
			"user",
			"employee",
			"employee_name",
			"source",
			"category",
			"level",
			"action",
			"http_method",
			"http_status",
			"duration_ms",
			"request_path",
			"reference_doctype",
			"reference_name",
			"trace_id",
			"request_id",
			"client_session_id",
			"client_route",
			"ip_address",
			"device_info",
			"user_agent",
			"summary",
			"error_type",
			"error_message",
			"response_preview",
			"breadcrumbs",
			"request_payload",
			"response_summary",
			"client_metadata",
			"integrity_hash",
		],
		order_by="event_time desc",
		limit_page_length=MAX_PER_STREAM,
	)
	truncated = len(rows) >= MAX_PER_STREAM
	return (
		[
			{
				"id": f"audit:{r.name}",
				"stream": "audit",
				"event_time": _format_ts(r.event_time),
				"user": r.user or "",
				"employee": r.employee or "",
				"employee_name": r.employee_name or "",
				"source": r.source or "Desk",
				"category": r.category or "System",
				"level": r.level or "Info",
				"action": r.action or "",
				"http_method": r.http_method or "",
				"http_status": cint(r.http_status),
				"duration_ms": cint(r.duration_ms),
				"reference_doctype": r.reference_doctype or "",
				"reference_name": r.reference_name or "",
				"trace_id": r.trace_id or "",
				"request_id": r.request_id or "",
				"ip_address": r.ip_address or "",
				"summary": r.summary or r.action or "",
				"error_type": r.error_type or "",
				"error_message": r.error_message or "",
				"record_doctype": "HRM User Activity Log",
				"record_name": r.name,
				"integrity_hash": r.integrity_hash or "",
				"integrity_verified": verify_integrity_hash(r),
				"detail": {
					"request_path": r.request_path or "",
					"client_session_id": r.client_session_id or "",
					"client_route": r.client_route or "",
					"device_info": r.device_info or "",
					"response_preview": r.response_preview or "",
					"breadcrumbs": r.breadcrumbs or "",
					"user_agent": r.user_agent or "",
					"request_payload": _parse_json_safe(r.request_payload),
					"response_summary": _parse_json_safe(r.response_summary),
					"client_metadata": _parse_json_safe(r.client_metadata),
				},
			}
			for r in rows
		],
		truncated,
	)


def _is_hrm_error_row(row, hrm_doctypes: frozenset[str], audit_trace_ids: set[str]) -> bool:
	if row.trace_id and row.trace_id in audit_trace_ids:
		return True
	if row.reference_doctype and row.reference_doctype in hrm_doctypes:
		return True
	hay = f"{row.method or ''} {row.error or ''}".lower()
	return "custom_hr" in hay or "hrms" in hay


def _fetch_error_log_events(subject: dict, from_dt: str, to_dt: str, audit_trace_ids: set[str], hrm_doctypes: frozenset[str]) -> list[dict]:
	filters = {"creation": ["between", [from_dt, to_dt]]}
	or_filters = None
	if subject["user"] and audit_trace_ids:
		or_filters = [
			["Error Log", "owner", "=", subject["user"]],
			["Error Log", "trace_id", "in", list(audit_trace_ids)[:100]],
		]
	elif subject["user"]:
		filters["owner"] = subject["user"]
	elif subject["employee"]:
		filters["reference_name"] = subject["employee"]

	rows = frappe.get_all(
		"Error Log",
		filters=filters,
		or_filters=or_filters,
		fields=["name", "creation", "owner", "method", "error", "reference_doctype", "reference_name", "trace_id"],
		order_by="creation desc",
		limit_page_length=MAX_PER_STREAM,
	)
	out = []
	for r in rows:
		if not _is_hrm_error_row(r, hrm_doctypes, audit_trace_ids):
			continue
		lines = [ln.strip() for ln in str(r.error or "").splitlines() if ln.strip()]
		last_line = lines[-1] if lines else (r.method or "Server Error")
		out.append(
			{
				"id": f"error_log:{r.name}",
				"stream": "error_log",
				"event_time": _format_ts(r.creation),
				"user": r.owner or "",
				"employee": subject["employee"] if subject["user"] and r.owner == subject["user"] else "",
				"employee_name": subject["employee_name"] if subject["user"] and r.owner == subject["user"] else "",
				"source": "System",
				"category": "System",
				"level": "Error",
				"action": r.method or "Error Log",
				"http_method": "",
				"http_status": 500,
				"duration_ms": 0,
				"reference_doctype": r.reference_doctype or "",
				"reference_name": r.reference_name or "",
				"trace_id": r.trace_id or "",
				"request_id": "",
				"ip_address": "",
				"summary": f"{r.method or 'Server Error'}: {last_line}"[:300],
				"error_type": "ServerException",
				"error_message": str(r.error or "")[:4000],
				"record_doctype": "Error Log",
				"record_name": r.name,
				"integrity_hash": "",
				"detail": {"traceback": str(r.error or "")[:8000]},
			}
		)
	return out


def _fetch_activity_log_events(subject: dict, from_dt: str, to_dt: str, *, only_errors: bool = False) -> list[dict]:
	filters = {"communication_date": ["between", [from_dt, to_dt]]}
	if only_errors:
		filters["status"] = "Failed"
	if subject["user"]:
		filters["user"] = subject["user"]
	elif subject["employee"]:
		return []
	rows = frappe.get_all(
		"Activity Log",
		filters=filters,
		fields=["name", "communication_date", "user", "full_name", "operation", "status", "subject", "ip_address", "reference_doctype", "reference_name"],
		order_by="communication_date desc",
		limit_page_length=MAX_PER_STREAM,
	)
	return [
		{
			"id": f"activity:{r.name}",
			"stream": "activity",
			"event_time": _format_ts(r.communication_date),
			"user": r.user or "",
			"employee": subject["employee"] if subject["user"] and r.user == subject["user"] else "",
			"employee_name": r.full_name or "",
			"source": "Desk",
			"category": "Auth" if (r.operation or "") in ("Login", "Logout", "Impersonate") else "System",
			"level": "Error" if (r.status or "") == "Failed" else "Info",
			"action": r.operation or "Activity Log",
			"http_method": "",
			"http_status": 0,
			"duration_ms": 0,
			"reference_doctype": r.reference_doctype or "",
			"reference_name": r.reference_name or "",
			"trace_id": "",
			"request_id": "",
			"ip_address": r.ip_address or "",
			"summary": _strip_html(r.subject) or f"{r.operation or 'Activity'} ({r.status or 'Success'})",
			"error_type": "AuthFailed" if (r.status or "") == "Failed" else "",
			"error_message": _strip_html(r.subject) if (r.status or "") == "Failed" else "",
			"record_doctype": "Activity Log",
			"record_name": r.name,
			"integrity_hash": "",
			"detail": {"operation": r.operation or "", "status": r.status or ""},
		}
		for r in rows
	]


def _fetch_access_log_events(subject: dict, from_dt: str, to_dt: str, hrm_doctypes: frozenset[str], hrm_reports: frozenset[str]) -> list[dict]:
	filters = {"timestamp": ["between", [from_dt, to_dt]]}
	if subject["user"]:
		filters["user"] = subject["user"]
	elif subject["employee"]:
		return []
	rows = frappe.get_all(
		"Access Log",
		filters=filters,
		fields=["name", "timestamp", "user", "export_from", "reference_document", "file_type", "report_name", "method", "page"],
		order_by="timestamp desc",
		limit_page_length=MAX_PER_STREAM,
	)
	rows = [
		r
		for r in rows
		if (r.export_from and r.export_from in hrm_doctypes)
		or (r.report_name and r.report_name in hrm_reports)
	]
	return [
		{
			"id": f"access:{r.name}",
			"stream": "access",
			"event_time": _format_ts(r.timestamp),
			"user": r.user or "",
			"employee": subject["employee"] if subject["user"] and r.user == subject["user"] else "",
			"employee_name": subject["employee_name"] if subject["user"] and r.user == subject["user"] else "",
			"source": "Desk",
			"category": "Document",
			"level": "Info",
			"action": r.method or "Access Log",
			"http_method": "",
			"http_status": 0,
			"duration_ms": 0,
			"reference_doctype": r.export_from or "",
			"reference_name": r.reference_document or "",
			"trace_id": "",
			"request_id": "",
			"ip_address": "",
			"summary": f"Akses/Export {r.report_name or r.export_from or r.page or ''} ({r.file_type or r.method or ''})".strip()[:300],
			"error_type": "",
			"error_message": "",
			"record_doctype": "Access Log",
			"record_name": r.name,
			"integrity_hash": "",
			"detail": {
				"file_type": r.file_type or "",
				"report_name": r.report_name or "",
				"page": r.page or "",
			},
		}
		for r in rows
	]


def _summarize_version_data(raw_data: str) -> tuple[str, dict]:
	parsed = _parse_json_safe(raw_data)
	if not isinstance(parsed, dict):
		return "Perubahan dokumen", {}
	changes = []
	for item in (parsed.get("changed") or [])[:8]:
		if isinstance(item, list) and len(item) >= 3:
			changes.append(f"{item[0]}: {item[1]} -> {item[2]}")
	added = len(parsed.get("added") or [])
	removed = len(parsed.get("removed") or [])
	parts = []
	if changes:
		parts.append("; ".join(changes[:3]))
	if added:
		parts.append(f"+{added} baris")
	if removed:
		parts.append(f"-{removed} baris")
	return (", ".join(parts) or "Dokumen diperbarui")[:300], parsed


def _fetch_version_events(subject: dict, from_dt: str, to_dt: str, hrm_doctypes: frozenset[str]) -> list[dict]:
	filters = {
		"creation": ["between", [from_dt, to_dt]],
		"ref_doctype": ["in", list(hrm_doctypes)],
	}
	if subject["user"]:
		filters["owner"] = subject["user"]
	elif subject["employee"]:
		filters["docname"] = subject["employee"]
	rows = frappe.get_all(
		"Version",
		filters=filters,
		fields=["name", "creation", "owner", "ref_doctype", "docname", "data"],
		order_by="creation desc",
		limit_page_length=MAX_PER_STREAM,
	)
	out = []
	for r in rows:
		summary, parsed = _summarize_version_data(r.data)
		out.append(
			{
				"id": f"version:{r.name}",
				"stream": "version",
				"event_time": _format_ts(r.creation),
				"user": r.owner or "",
				"employee": subject["employee"] if subject["user"] and r.owner == subject["user"] else "",
				"employee_name": subject["employee_name"] if subject["user"] and r.owner == subject["user"] else "",
				"source": "Desk",
				"category": "Document",
				"level": "Info",
				"action": f"edit:{r.ref_doctype}",
				"http_method": "",
				"http_status": 0,
				"duration_ms": 0,
				"reference_doctype": r.ref_doctype or "",
				"reference_name": r.docname or "",
				"trace_id": "",
				"request_id": "",
				"ip_address": "",
				"summary": f"Ubah {r.ref_doctype} {r.docname}: {summary}"[:300],
				"error_type": "",
				"error_message": "",
				"record_doctype": "Version",
				"record_name": r.name,
				"integrity_hash": "",
				"detail": {"version_diff": parsed},
			}
		)
	return out


def _fetch_comment_events(subject: dict, from_dt: str, to_dt: str, hrm_doctypes: frozenset[str]) -> list[dict]:
	filters = {
		"creation": ["between", [from_dt, to_dt]],
		"reference_doctype": ["in", list(hrm_doctypes)],
	}
	or_filters = None
	if subject["user"]:
		or_filters = {"owner": subject["user"], "comment_email": subject["user"]}
	elif subject["employee"]:
		filters["reference_name"] = subject["employee"]
	rows = frappe.get_all(
		"Comment",
		filters=filters,
		or_filters=or_filters,
		fields=["name", "creation", "owner", "comment_type", "reference_doctype", "reference_name", "content"],
		order_by="creation desc",
		limit_page_length=MAX_PER_STREAM,
	)
	return [
		{
			"id": f"comment:{r.name}",
			"stream": "comment",
			"event_time": _format_ts(r.creation),
			"user": r.owner or "",
			"employee": subject["employee"] if subject["user"] and r.owner == subject["user"] else "",
			"employee_name": subject["employee_name"] if subject["user"] and r.owner == subject["user"] else "",
			"source": "Desk",
			"category": "Communication" if (r.comment_type or "") == "Comment" else "Document",
			"level": "Info",
			"action": f"comment:{r.comment_type or 'Info'}",
			"http_method": "",
			"http_status": 0,
			"duration_ms": 0,
			"reference_doctype": r.reference_doctype or "",
			"reference_name": r.reference_name or "",
			"trace_id": "",
			"request_id": "",
			"ip_address": "",
			"summary": f"[{r.comment_type or 'Comment'}] {_strip_html(r.content)}"[:300],
			"error_type": "",
			"error_message": "",
			"record_doctype": "Comment",
			"record_name": r.name,
			"integrity_hash": "",
			"detail": {"comment_type": r.comment_type or "", "content": _strip_html(r.content, 2000)},
		}
		for r in rows
	]


def _fetch_email_queue_events(subject: dict, from_dt: str, to_dt: str, hrm_doctypes: frozenset[str], *, only_errors: bool = False) -> list[dict]:
	emails = subject["emails"]
	params = {
		"from_dt": from_dt,
		"to_dt": to_dt,
		"limit": MAX_PER_STREAM,
		"hrm_doctypes": tuple(hrm_doctypes),
	}
	where_clauses = [
		"eq.creation BETWEEN %(from_dt)s AND %(to_dt)s",
		"eq.reference_doctype IN %(hrm_doctypes)s",
	]
	if only_errors:
		where_clauses.append("(eq.status IN ('Error', 'Not Sent') OR IFNULL(eq.error, '') != '')")
	if subject["user"] or emails:
		parts = []
		if subject["user"]:
			parts.append("eq.owner = %(user)s")
			params["user"] = subject["user"]
		if emails:
			parts.append("LOWER(eq.sender) IN %(emails)s")
			parts.append("EXISTS (SELECT 1 FROM `tabEmail Queue Recipient` eqr WHERE eqr.parent = eq.name AND LOWER(eqr.recipient) IN %(emails)s)")
			params["emails"] = tuple(emails)
		where_clauses.append("(" + " OR ".join(parts) + ")")
	elif subject["employee"]:
		where_clauses.append("eq.reference_name = %(employee)s")
		params["employee"] = subject["employee"]

	rows = frappe.db.sql(
		f"""
		SELECT eq.name, eq.creation, eq.owner, eq.sender, eq.status, eq.error,
			eq.reference_doctype, eq.reference_name,
			GROUP_CONCAT(eqr.recipient SEPARATOR ', ') AS recipients
		FROM `tabEmail Queue` eq
		LEFT JOIN `tabEmail Queue Recipient` eqr ON eqr.parent = eq.name
		WHERE {' AND '.join(where_clauses)}
		GROUP BY eq.name
		ORDER BY eq.creation DESC
		LIMIT %(limit)s
		""",
		params,
		as_dict=True,
	)
	out = []
	for r in rows:
		is_err = (r.status or "") == "Error" or bool(r.error)
		out.append(
			{
				"id": f"email:{r.name}",
				"stream": "email",
				"event_time": _format_ts(r.creation),
				"user": r.owner or "",
				"employee": subject["employee"] or "",
				"employee_name": subject["employee_name"] or "",
				"source": "System",
				"category": "Communication",
				"level": "Error" if is_err else ("Warning" if (r.status or "") == "Not Sent" else "Info"),
				"action": f"email:{r.status or 'Queued'}",
				"http_method": "",
				"http_status": 0,
				"duration_ms": 0,
				"reference_doctype": r.reference_doctype or "",
				"reference_name": r.reference_name or "",
				"trace_id": "",
				"request_id": "",
				"ip_address": "",
				"summary": f"Email [{r.status}] ke {r.recipients or '-'} ({r.reference_doctype or 'Umum'})"[:300],
				"error_type": "EmailError" if is_err else "",
				"error_message": str(r.error or "")[:4000],
				"record_doctype": "Email Queue",
				"record_name": r.name,
				"integrity_hash": "",
				"detail": {"sender": r.sender or "", "recipients": r.recipients or "", "status": r.status or ""},
			}
		)
	return out


def _fetch_communication_events(subject: dict, from_dt: str, to_dt: str, hrm_doctypes: frozenset[str], *, only_errors: bool = False) -> list[dict]:
	filters = {
		"creation": ["between", [from_dt, to_dt]],
		"reference_doctype": ["in", list(hrm_doctypes)],
	}
	if only_errors:
		filters["delivery_status"] = ["in", ["Error", "Bounced", "Rejected"]]
	or_filters = None
	if subject["user"] or subject["emails"]:
		or_filters = []
		if subject["user"]:
			or_filters.append(["Communication", "owner", "=", subject["user"]])
		for em in subject["emails"]:
			or_filters.append(["Communication", "sender", "like", f"%{em}%"])
			or_filters.append(["Communication", "recipients", "like", f"%{em}%"])
	elif subject["employee"]:
		filters["reference_name"] = subject["employee"]

	rows = frappe.get_all(
		"Communication",
		filters=filters,
		or_filters=or_filters,
		fields=[
			"name",
			"creation",
			"owner",
			"communication_medium",
			"sent_or_received",
			"sender",
			"recipients",
			"subject",
			"content",
			"delivery_status",
			"reference_doctype",
			"reference_name",
		],
		order_by="creation desc",
		limit_page_length=MAX_PER_STREAM,
	)
	out = []
	for r in rows:
		is_err = (r.delivery_status or "") in ("Error", "Bounced", "Rejected")
		out.append(
			{
				"id": f"communication:{r.name}",
				"stream": "communication",
				"event_time": _format_ts(r.creation),
				"user": r.owner or "",
				"employee": subject["employee"] or "",
				"employee_name": subject["employee_name"] or "",
				"source": "System",
				"category": "Communication",
				"level": "Error" if is_err else "Info",
				"action": f"{r.communication_medium or 'Communication'}:{r.sent_or_received or ''}".strip(":"),
				"http_method": "",
				"http_status": 0,
				"duration_ms": 0,
				"reference_doctype": r.reference_doctype or "",
				"reference_name": r.reference_name or "",
				"trace_id": "",
				"request_id": "",
				"ip_address": "",
				"summary": f"[{r.communication_medium or 'Email'} {r.sent_or_received or ''}] {r.subject or _strip_html(r.content, 120)}"[:300],
				"error_type": r.delivery_status if is_err else "",
				"error_message": f"Delivery status: {r.delivery_status}" if is_err else "",
				"record_doctype": "Communication",
				"record_name": r.name,
				"integrity_hash": "",
				"detail": {
					"sender": r.sender or "",
					"recipients": r.recipients or "",
					"delivery_status": r.delivery_status or "",
					"content": _strip_html(r.content, 2000),
				},
			}
		)
	return out


def _fetch_notification_events(subject: dict, from_dt: str, to_dt: str, hrm_doctypes: frozenset[str]) -> list[dict]:
	filters = {
		"creation": ["between", [from_dt, to_dt]],
		"document_type": ["in", list(hrm_doctypes)],
	}
	or_filters = None
	if subject["user"]:
		or_filters = {"for_user": subject["user"], "from_user": subject["user"]}
	elif subject["employee"]:
		filters["document_name"] = subject["employee"]
	rows = frappe.get_all(
		"Notification Log",
		filters=filters,
		or_filters=or_filters,
		fields=["name", "creation", "for_user", "from_user", "type", "subject", "document_type", "document_name", "read"],
		order_by="creation desc",
		limit_page_length=MAX_PER_STREAM,
	)
	return [
		{
			"id": f"notification:{r.name}",
			"stream": "notification",
			"event_time": _format_ts(r.creation),
			"user": r.for_user or r.from_user or "",
			"employee": subject["employee"] or "",
			"employee_name": subject["employee_name"] or "",
			"source": "System",
			"category": "Communication",
			"level": "Info",
			"action": f"notification:{r.type or 'Alert'}",
			"http_method": "",
			"http_status": 0,
			"duration_ms": 0,
			"reference_doctype": r.document_type or "",
			"reference_name": r.document_name or "",
			"trace_id": "",
			"request_id": "",
			"ip_address": "",
			"summary": f"Notifikasi ({r.for_user}): {_strip_html(r.subject)}"[:300],
			"error_type": "",
			"error_message": "",
			"record_doctype": "Notification Log",
			"record_name": r.name,
			"integrity_hash": "",
			"detail": {"for_user": r.for_user or "", "from_user": r.from_user or "", "read": cint(r.read)},
		}
		for r in rows
	]


def _fetch_contract_notification_events(subject: dict, from_dt: str, to_dt: str, *, only_errors: bool = False) -> list[dict]:
	if not frappe.db.table_exists("Contract Notification Log"):
		return []
	filters = {"creation": ["between", [from_dt, to_dt]]}
	if only_errors:
		filters["status"] = ["in", ["Failed", "Skipped"]]
	or_filters = None
	if subject["employee"] and subject["emails"]:
		or_filters = [
			["Contract Notification Log", "employee", "=", subject["employee"]],
			["Contract Notification Log", "recipient", "in", subject["emails"]],
		]
	elif subject["employee"]:
		filters["employee"] = subject["employee"]
	elif subject["emails"]:
		filters["recipient"] = ["in", subject["emails"]]
	rows = frappe.get_all(
		"Contract Notification Log",
		filters=filters,
		or_filters=or_filters,
		fields=["name", "creation", "employee", "contract_end_date", "reminder_days", "recipient", "recipient_type", "status", "details"],
		order_by="creation desc",
		limit_page_length=MAX_PER_STREAM,
	)
	return [
		{
			"id": f"contract_notification:{r.name}",
			"stream": "contract_notification",
			"event_time": _format_ts(r.creation),
			"user": subject["user"] or "",
			"employee": r.employee or "",
			"employee_name": subject["employee_name"] or "",
			"source": "System",
			"category": "Communication",
			"level": "Error" if (r.status or "") == "Failed" else ("Warning" if (r.status or "") == "Skipped" else "Info"),
			"action": f"contract_reminder:{r.status}",
			"http_method": "",
			"http_status": 0,
			"duration_ms": 0,
			"reference_doctype": "Employee",
			"reference_name": r.employee or "",
			"trace_id": "",
			"request_id": "",
			"ip_address": "",
			"summary": f"Pengingat kontrak H-{r.reminder_days} ke {r.recipient} [{r.status}]"[:300],
			"error_type": "ContractReminderFailed" if (r.status or "") == "Failed" else "",
			"error_message": (r.details or "") if (r.status or "") == "Failed" else "",
			"record_doctype": "Contract Notification Log",
			"record_name": r.name,
			"integrity_hash": "",
			"detail": {
				"recipient": r.recipient or "",
				"recipient_type": r.recipient_type or "",
				"contract_end_date": str(r.contract_end_date or ""),
				"details": r.details or "",
			},
		}
		for r in rows
	]


def _fetch_whatsapp_events(subject: dict, from_dt: str, to_dt: str, hrm_doctypes: frozenset[str], *, only_errors: bool = False) -> list[dict]:
	if not frappe.db.table_exists("WhatsApp Message"):
		return []
	filters = {
		"creation": ["between", [from_dt, to_dt]],
		"reference_doctype": ["in", list(hrm_doctypes)],
	}
	if only_errors:
		filters["status"] = ["in", ["Failed", "Error", "failed", "error"]]
	or_filters = None
	if subject["user"] or subject["phone"]:
		or_filters = []
		if subject["user"]:
			or_filters.append(["WhatsApp Message", "owner", "=", subject["user"]])
		digits = re.sub(r"\D+", "", subject["phone"] or "")
		if len(digits) >= 8:
			tail = digits[-8:]
			or_filters.append(["WhatsApp Message", "to", "like", f"%{tail}"])
			or_filters.append(["WhatsApp Message", "from", "like", f"%{tail}"])
	elif subject["employee"]:
		filters["reference_name"] = subject["employee"]

	try:
		rows = frappe.get_all(
			"WhatsApp Message",
			filters=filters,
			or_filters=or_filters,
			fields=["name", "creation", "owner", "type", "status", "to", "from", "message", "reference_doctype", "reference_name"],
			order_by="creation desc",
			limit_page_length=MAX_PER_STREAM,
		)
	except Exception:
		return []

	out = []
	for r in rows:
		is_err = (r.status or "").lower() in ("failed", "error")
		out.append(
			{
				"id": f"whatsapp:{r.name}",
				"stream": "whatsapp",
				"event_time": _format_ts(r.creation),
				"user": r.owner or "",
				"employee": subject["employee"] or "",
				"employee_name": subject["employee_name"] or "",
				"source": "System",
				"category": "Communication",
				"level": "Error" if is_err else "Info",
				"action": f"whatsapp:{r.type or 'Message'}",
				"http_method": "",
				"http_status": 0,
				"duration_ms": 0,
				"reference_doctype": r.reference_doctype or "",
				"reference_name": r.reference_name or "",
				"trace_id": "",
				"request_id": "",
				"ip_address": "",
				"summary": f"WhatsApp [{r.type or ''} {r.status or ''}] {_strip_html(r.message, 140)}"[:300],
				"error_type": "WhatsAppFailed" if is_err else "",
				"error_message": _strip_html(r.message, 400) if is_err else "",
				"record_doctype": "WhatsApp Message",
				"record_name": r.name,
				"integrity_hash": "",
				"detail": {"to": r.get("to") or "", "from": r.get("from") or "", "status": r.status or ""},
			}
		)
	return out


STREAM_GROUPS = {
	"all": {"audit", "error_log", "activity", "access", "version", "comment", "email", "communication", "notification", "contract_notification", "whatsapp"},
	"audit": {"audit"},
	"errors": {"audit", "error_log", "email", "communication", "contract_notification", "whatsapp", "activity"},
	"communication": {"email", "communication", "notification", "contract_notification", "whatsapp", "comment"},
	"document": {"audit", "version", "comment", "access"},
	"auth": {"audit", "activity"},
}


def filter_and_summarize_events(
	events: list[dict],
	*,
	category: str | None = None,
	level: str | None = None,
	source: str | None = None,
	search: str | None = None,
	only_errors: bool = False,
) -> tuple[list[dict], dict]:
	needle = (search or "").strip().lower()
	filtered = []
	for ev in events:
		if only_errors and ev.get("level") not in ("Error", "Warning"):
			continue
		if category and ev.get("category") != category:
			continue
		if level and ev.get("level") != level:
			continue
		if source and ev.get("source") != source:
			continue
		plain = ev.get("plain") if isinstance(ev.get("plain"), dict) else explain_activity(ev)
		ev["plain"] = plain
		if needle:
			detail = ev.get("detail") or {}
			client_meta = detail.get("client_metadata") if isinstance(detail.get("client_metadata"), dict) else {}
			hay = " ".join(
				[
					*(
						str(ev.get(k) or "")
						for k in (
							"summary",
							"action",
							"error_type",
							"error_message",
							"reference_doctype",
							"reference_name",
							"trace_id",
							"request_id",
							"user",
							"employee",
							"employee_name",
							"ip_address",
						)
					),
					*(
						str(plain.get(k) or "")
						for k in ("what", "when_doing", "problem", "hint", "category_label", "level_label", "source_label")
					),
					str(detail.get("request_path") or ""),
					str(client_meta.get("client_session_id") or ""),
					str(client_meta.get("route") or ""),
					str(client_meta.get("url") or ""),
				]
			).lower()
			if needle not in hay:
				continue
		filtered.append(ev)

	filtered.sort(key=lambda item: item.get("event_time") or "", reverse=True)

	summary = {
		"total": len(filtered),
		"error_count": sum(1 for e in filtered if e.get("level") == "Error"),
		"warning_count": sum(1 for e in filtered if e.get("level") == "Warning"),
		"communication_count": sum(1 for e in filtered if e.get("category") == "Communication"),
		"client_event_count": sum(1 for e in filtered if e.get("http_method") == "CLIENT" or e.get("category") == "Client Error"),
		"document_count": sum(1 for e in filtered if e.get("stream") in ("version", "access") or e.get("category") == "Document"),
	}
	return filtered, summary


def _collect_federated_events(
	*,
	user: str | None = None,
	employee: str | None = None,
	from_date: str | None = None,
	to_date: str | None = None,
	stream: str | None = None,
	category: str | None = None,
	level: str | None = None,
	source: str | None = None,
	search: str | None = None,
) -> tuple[list[dict], dict, dict]:
	subject = _resolve_subject(user, employee)
	start_s, end_s, from_dt, to_dt = _date_window(from_date, to_date)
	stream_key = (stream or "all").strip().lower()
	enabled = STREAM_GROUPS.get(stream_key, STREAM_GROUPS["all"])
	only_errors = stream_key == "errors" or (level in ("Error", "Warning"))
	hrm_doctypes = get_hrm_doctypes()
	hrm_reports = get_hrm_reports()

	events = []
	truncated_streams = []
	audit_traces: set[str] = set()
	if "audit" in enabled:
		audit_rows, audit_trunc = _fetch_audit_events(
			subject,
			from_dt,
			to_dt,
			category=category or None,
			level=level or None,
			source=source or None,
			only_errors=(stream_key == "errors"),
		)
		events.extend(audit_rows)
		if audit_trunc:
			truncated_streams.append("audit")
		audit_traces = {r["trace_id"] for r in audit_rows if r.get("trace_id")}
	if "error_log" in enabled:
		rows = _fetch_error_log_events(subject, from_dt, to_dt, audit_traces, hrm_doctypes)
		events.extend(rows)
		if len(rows) >= MAX_PER_STREAM:
			truncated_streams.append("error_log")
	if "activity" in enabled:
		rows = _fetch_activity_log_events(subject, from_dt, to_dt, only_errors=only_errors)
		events.extend(rows)
		if len(rows) >= MAX_PER_STREAM:
			truncated_streams.append("activity")
	if "access" in enabled and not only_errors:
		rows = _fetch_access_log_events(subject, from_dt, to_dt, hrm_doctypes, hrm_reports)
		events.extend(rows)
		if len(rows) >= MAX_PER_STREAM:
			truncated_streams.append("access")
	if "version" in enabled and not only_errors:
		rows = _fetch_version_events(subject, from_dt, to_dt, hrm_doctypes)
		events.extend(rows)
		if len(rows) >= MAX_PER_STREAM:
			truncated_streams.append("version")
	if "comment" in enabled and not only_errors:
		rows = _fetch_comment_events(subject, from_dt, to_dt, hrm_doctypes)
		events.extend(rows)
		if len(rows) >= MAX_PER_STREAM:
			truncated_streams.append("comment")
	if "email" in enabled:
		rows = _fetch_email_queue_events(subject, from_dt, to_dt, hrm_doctypes, only_errors=only_errors)
		events.extend(rows)
		if len(rows) >= MAX_PER_STREAM:
			truncated_streams.append("email")
	if "communication" in enabled:
		rows = _fetch_communication_events(subject, from_dt, to_dt, hrm_doctypes, only_errors=only_errors)
		events.extend(rows)
		if len(rows) >= MAX_PER_STREAM:
			truncated_streams.append("communication")
	if "notification" in enabled and not only_errors:
		rows = _fetch_notification_events(subject, from_dt, to_dt, hrm_doctypes)
		events.extend(rows)
		if len(rows) >= MAX_PER_STREAM:
			truncated_streams.append("notification")
	if "contract_notification" in enabled:
		rows = _fetch_contract_notification_events(subject, from_dt, to_dt, only_errors=only_errors)
		events.extend(rows)
		if len(rows) >= MAX_PER_STREAM:
			truncated_streams.append("contract_notification")
	if "whatsapp" in enabled:
		rows = _fetch_whatsapp_events(subject, from_dt, to_dt, hrm_doctypes, only_errors=only_errors)
		events.extend(rows)
		if len(rows) >= MAX_PER_STREAM:
			truncated_streams.append("whatsapp")

	filtered, summary = filter_and_summarize_events(
		events,
		category=category or None,
		level=level or None,
		source=source or None,
		search=search or None,
		only_errors=(stream_key == "errors"),
	)
	meta = {
		"from_date": start_s,
		"to_date": end_s,
		"subject": subject,
		"stream": stream_key,
		"truncated_streams": truncated_streams,
		"max_per_stream": MAX_PER_STREAM,
	}
	return filtered, summary, meta


@frappe.whitelist()
def get_user_activity_timeline(
	user: str | None = None,
	employee: str | None = None,
	from_date: str | None = None,
	to_date: str | None = None,
	stream: str = "all",
	category: str | None = None,
	level: str | None = None,
	source: str | None = None,
	search: str | None = None,
	start: int = 0,
	page_length: int = 50,
) -> dict:
	require_page_access(PAGE_NAME)
	filtered, summary, meta = _collect_federated_events(
		user=user,
		employee=employee,
		from_date=from_date,
		to_date=to_date,
		stream=stream,
		category=category,
		level=level,
		source=source,
		search=search,
	)
	offset = max(0, cint(start))
	limit = min(200, max(10, cint(page_length) or 50))
	return {
		"rows": filtered[offset : offset + limit],
		"total": len(filtered),
		"summary": summary,
		"meta": meta,
	}


@frappe.whitelist()
def export_user_activity(
	user: str | None = None,
	employee: str | None = None,
	from_date: str | None = None,
	to_date: str | None = None,
	stream: str = "all",
	category: str | None = None,
	level: str | None = None,
	source: str | None = None,
	search: str | None = None,
	fmt: str = "csv",
) -> dict:
	require_page_access(PAGE_NAME)
	filtered, summary, meta = _collect_federated_events(
		user=user,
		employee=employee,
		from_date=from_date,
		to_date=to_date,
		stream=stream,
		category=category,
		level=level,
		source=source,
		search=search,
	)
	rows = filtered[:MAX_EXPORT_ROWS]
	label_target = meta["subject"].get("employee") or meta["subject"].get("user") or "all-users"
	safe_target = re.sub(r"[^a-zA-Z0-9._-]+", "_", label_target)
	base_name = f"activity-evidence_{safe_target}_{meta['from_date']}_to_{meta['to_date']}"

	if (fmt or "csv").lower() == "json":
		rows_json = json.dumps(rows, ensure_ascii=False, default=str, sort_keys=True)
		bundle = {
			"exported_at": _format_ts(now_datetime()),
			"exported_by": frappe.session.user,
			"filters": {
				"user": user,
				"employee": employee,
				"from_date": meta["from_date"],
				"to_date": meta["to_date"],
				"stream": meta["stream"],
				"category": category,
				"level": level,
				"source": source,
				"search": search,
			},
			"summary": summary,
			"total_exported": len(rows),
			"bundle_sha256": hashlib.sha256(rows_json.encode("utf-8")).hexdigest(),
			"rows": rows,
		}
		return {
			"filename": f"{base_name}.json",
			"mime": "application/json;charset=utf-8",
			"content": json.dumps(bundle, ensure_ascii=False, indent=2, default=str),
		}

	buf = io.StringIO()
	columns = [
		"event_time",
		"level",
		"stream",
		"source",
		"category",
		"user",
		"employee",
		"employee_name",
		"plain_what",
		"plain_when_doing",
		"plain_problem",
		"plain_hint",
		"action",
		"http_method",
		"http_status",
		"duration_ms",
		"request_path",
		"reference_doctype",
		"reference_name",
		"summary",
		"error_type",
		"error_message",
		"ip_address",
		"trace_id",
		"request_id",
		"record_doctype",
		"record_name",
		"integrity_hash",
		"integrity_verified",
	]
	writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
	writer.writeheader()
	for row in rows:
		flat = dict(row)
		plain = row.get("plain") if isinstance(row.get("plain"), dict) else explain_activity(row)
		flat["plain_what"] = plain.get("what") or ""
		flat["plain_when_doing"] = plain.get("when_doing") or ""
		flat["plain_problem"] = plain.get("problem") or ""
		flat["plain_hint"] = plain.get("hint") or ""
		flat["request_path"] = (row.get("detail") or {}).get("request_path") or ""
		writer.writerow({col: _csv_safe(flat.get(col)) for col in columns})
	return {
		"filename": f"{base_name}.csv",
		"mime": "text/csv;charset=utf-8",
		"content": buf.getvalue(),
	}


def _csv_safe(value):
	if value is None:
		return ""
	if isinstance(value, (int, float, bool)):
		return value
	text = str(value)
	if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
		return f"'{text}"
	return text
