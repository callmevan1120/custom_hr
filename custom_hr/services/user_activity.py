# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

import json
import re
import time
from urllib.parse import unquote

import frappe
from frappe.utils import add_days, cint, now_datetime

DEFAULT_RETENTION_DAYS = 180
MAX_JSON_BYTES = 16000
MAX_STRING_LEN = 1200
MAX_LIST_ITEMS = 30
MAX_DICT_KEYS = 40
MAX_DEPTH = 4
MAX_RESPONSE_PARSE_BYTES = 131072
PURGE_BATCH_SIZE = 5000

VALID_SOURCES = ("Desk", "Mobile PWA", "Android", "API", "System")
VALID_LEVELS = ("Info", "Warning", "Error")
VALID_CATEGORIES = (
	"Auth",
	"Attendance",
	"Face",
	"Location",
	"Grooming",
	"Driver",
	"Leave",
	"Overtime",
	"Payroll",
	"Document",
	"Communication",
	"Client Error",
	"System",
)

SENSITIVE_KEY_TOKENS = (
	"password",
	"passwd",
	"pwd",
	"secret",
	"token",
	"cookie",
	"authorization",
	"api_key",
	"csrf",
	"sid",
	"credential",
	"private_key",
	"descriptor",
)

BINARY_KEY_NAMES = frozenset(
	{
		"photo",
		"photos",
		"face",
		"faces",
		"image",
		"images",
		"filedata",
		"content",
		"attachment",
		"attachments",
		"base64",
	}
)

IGNORED_PATH_PREFIXES = (
	"/assets/",
	"/files/",
	"/private/files/",
	"/favicon.ico",
	"/robots.txt",
	"/socket.io",
)

NOISY_READ_METHODS = frozenset(
	{
		"frappe.sessions.get_csrf_token",
		"frappe.desk.reportview.get",
		"frappe.desk.reportview.get_count",
		"frappe.desk.search.search_link",
		"frappe.desk.form.load.getdoc",
		"frappe.desk.notifications.get_notifications",
		"frappe.desk.desktop.get_workspace_sidebar_items",
		"frappe.desk.listview.get_list_settings",
		"frappe.client.get_list",
		"frappe.client.get_count",
		"frappe.client.get_value",
		"frappe.client.get",
		"frappe.core.doctype.user.user.get_all_roles",
		"frappe.model.db_query.get_list",
		"frappe.realtime.get_user_info",
		"frappe.desk.page.setup_wizard.setup_wizard.load_messages",
		"frappe.translate.get_all_translations",
		"custom_hr.api.user_activity.log_client_event",
		"custom_hr.api.user_activity.get_user_activity_timeline",
		"custom_hr.api.user_activity.get_activity_summary",
		"custom_hr.api.user_activity.get_activity_filters",
		"custom_hr.api.user_activity.export_user_activity",
		"custom_hr.api.checkin.get_checkin_context",
		"custom_hr.api.checkin.get_checkin_request_result",
		"custom_hr.api.face.get_face_status",
		"custom_hr.api.grooming.get_grooming_status",
		"custom_hr.api.driver_report.get_driver_report_status",
		"custom_hr.contract_notifications.get_expiring_contracts_popup",
	}
)

TRACKED_GET_METHODS = frozenset(
	{
		"custom_hr.api.checkin.validate_checkin_location",
		"frappe.desk.query_report.export_query",
		"frappe.utils.print_format.download_pdf",
		"hrms.api._download_pdf",
	}
)

HRM_MODULES = frozenset(
	{
		"HRM",
		"HR",
		"Payroll",
		"HR Setup",
		"Tenure",
		"Recruitment",
		"Shift and Attendance",
		"Leaves",
		"Expenses",
		"Performance",
		"Tax and Benefits",
	}
)

CORE_HR_DOCTYPES = frozenset(
	{
		"Employee",
		"Department",
		"Designation",
		"Holiday List",
		"Branch",
		"Employment Type",
		"Employee Group",
		"Employee Grade",
	}
)

HRM_REFERER_TOKENS = (
	"/hrms",
	"/app/hrm",
	"/app/employee-attendance-gallery",
	"/app/grooming-gallery",
	"/app/grooming-kuku-gallery",
	"/app/driver-position-gallery",
	"/app/leave-calendar",
	"/app/payroll-period-input",
	"/app/outlet-roster",
	"/app/hr",
	"/app/payroll",
	"/app/shift-attendance",
	"/app/leaves",
	"/app/expenses",
	"/app/recruitment",
	"/app/tenure",
	"/app/performance",
	"/app/tax-benefits",
)

DATA_URL_RE = re.compile(r"^data:[^;]+;base64,", re.IGNORECASE)
HTML_TAG_RE = re.compile(r"<[^>]+>")


def _is_sensitive_key(key: str | None) -> bool:
	if not key:
		return False
	lower = str(key).lower()
	return any(token in lower for token in SENSITIVE_KEY_TOKENS)


def _is_binary_key(key: str | None) -> bool:
	if not key:
		return False
	return str(key).lower() in BINARY_KEY_NAMES


def _looks_like_base64_blob(value: str) -> bool:
	if DATA_URL_RE.match(value):
		return True
	return len(value) > 400 and " " not in value[:120] and "\n" not in value[:120]


def sanitize_value(value, key: str | None = None, depth: int = 0):
	if _is_sensitive_key(key):
		return "[redacted]"
	if value is None or isinstance(value, (bool, int, float)):
		return value
	if depth >= MAX_DEPTH:
		return "[truncated]"
	if isinstance(value, bytes):
		return f"[redacted-binary: {len(value)} bytes]"
	if isinstance(value, str):
		if _is_binary_key(key) and len(value) > 120:
			return f"[redacted-binary: {len(value)} chars]"
		if _looks_like_base64_blob(value):
			return f"[redacted-binary: {len(value)} chars]"
		if len(value) > MAX_STRING_LEN:
			return value[:MAX_STRING_LEN] + "...[truncated]"
		return value
	if isinstance(value, dict):
		out = {}
		for idx, (k, v) in enumerate(value.items()):
			if idx >= MAX_DICT_KEYS:
				out["_truncated_keys"] = len(value) - MAX_DICT_KEYS
				break
			out[str(k)] = sanitize_value(v, key=str(k), depth=depth + 1)
		return out
	if isinstance(value, (list, tuple, set)):
		items = list(value)
		sanitized = [sanitize_value(item, key=key, depth=depth + 1) for item in items[:MAX_LIST_ITEMS]]
		if len(items) > MAX_LIST_ITEMS:
			sanitized.append(f"...[{len(items) - MAX_LIST_ITEMS} more items]")
		return sanitized
	text = str(value)
	return text[:MAX_STRING_LEN] + "...[truncated]" if len(text) > MAX_STRING_LEN else text


def safe_json_dumps(value, max_bytes: int = MAX_JSON_BYTES) -> str:
	if value in (None, "", {}, []):
		return ""
	sanitized = sanitize_value(value)
	try:
		encoded = json.dumps(sanitized, ensure_ascii=False, default=str, separators=(",", ":"))
	except Exception:
		encoded = json.dumps({"raw": str(sanitized)[:MAX_STRING_LEN]}, ensure_ascii=False)
	if len(encoded.encode("utf-8")) <= max_bytes:
		return encoded
	trimmed = encoded[: max(256, max_bytes - 64)]
	return json.dumps({"truncated": True, "preview": trimmed}, ensure_ascii=False)


def extract_action(path: str, form_dict: dict | None = None) -> str:
	form = form_dict or {}
	cmd = form.get("cmd")
	if isinstance(cmd, str) and cmd.strip():
		return cmd.strip()
	if path.startswith("/api/method/"):
		return unquote(path[len("/api/method/") :]).strip("/")
	if path.startswith("/api/v2/method/"):
		return unquote(path[len("/api/v2/method/") :]).strip("/")
	if path.startswith("/api/resource/"):
		parts = [unquote(p) for p in path[len("/api/resource/") :].split("/") if p]
		return f"resource:{parts[0]}" if parts else "resource"
	if path.startswith("/api/v2/document/"):
		parts = [unquote(p) for p in path[len("/api/v2/document/") :].split("/") if p]
		return f"document:{parts[0]}" if parts else "document"
	return path or ""


def should_capture_request(http_method: str, path: str, action: str, status_code: int) -> bool:
	method = (http_method or "").upper()
	if method in ("OPTIONS", "HEAD"):
		return False
	if any(path.startswith(prefix) for prefix in IGNORED_PATH_PREFIXES):
		return False
	if action == "custom_hr.api.user_activity.log_client_event":
		return False
	if action.startswith("custom_hr.api.user_activity.") and status_code < 400:
		return False
	if status_code >= 400:
		return path.startswith("/api/") or bool(action and not path.startswith("/assets/"))
	if action in TRACKED_GET_METHODS:
		return True
	if method in ("POST", "PUT", "PATCH", "DELETE"):
		if action in NOISY_READ_METHODS:
			return False
		return path.startswith("/api/") or bool(action)
	return False


def get_hrm_doctypes() -> frozenset[str]:
	cached = frappe.cache.get_value("custom_hr:hrm_scoped_doctypes")
	if isinstance(cached, list) and cached:
		return frozenset(cached)
	rows = frappe.get_all("DocType", filters={"module": ["in", list(HRM_MODULES)]}, pluck="name")
	merged = sorted(set(rows) | CORE_HR_DOCTYPES)
	frappe.cache.set_value("custom_hr:hrm_scoped_doctypes", merged, expires_in_sec=600)
	return frozenset(merged)


def get_hrm_reports() -> frozenset[str]:
	cached = frappe.cache.get_value("custom_hr:hrm_scoped_reports")
	if isinstance(cached, list) and cached:
		return frozenset(cached)
	rows = frappe.get_all("Report", filters={"module": ["in", list(HRM_MODULES)]}, pluck="name")
	merged = sorted(set(rows))
	frappe.cache.set_value("custom_hr:hrm_scoped_reports", merged, expires_in_sec=600)
	return frozenset(merged)


def is_hrm_request(
	action: str,
	path: str,
	referer: str = "",
	reference_doctype: str = "",
	form_dict: dict | None = None,
	hrm_doctypes: frozenset[str] | None = None,
	hrm_reports: frozenset[str] | None = None,
) -> bool:
	act = (action or "").strip()
	if act.startswith(("custom_hr.", "hrms.")):
		return True
	low_path = (path or "").lower()
	low_ref = (referer or "").lower()
	if low_path.startswith("/hrms") or any(tok in low_ref for tok in HRM_REFERER_TOKENS):
		return True

	dt_set = hrm_doctypes if hrm_doctypes is not None else get_hrm_doctypes()
	if reference_doctype and reference_doctype in dt_set:
		return True

	form = form_dict or {}
	attached_dt = form.get("doctype") or form.get("reference_doctype") or form.get("dt")
	if attached_dt and str(attached_dt) in dt_set:
		return True

	report_name = form.get("report_name")
	if report_name:
		rep_set = hrm_reports if hrm_reports is not None else get_hrm_reports()
		if str(report_name) in rep_set:
			return True

	return False


def detect_source(path: str, referer: str, user_agent: str, explicit_source: str | None = None) -> str:
	if explicit_source in VALID_SOURCES:
		return explicit_source
	ref = (referer or "").lower()
	ua = (user_agent or "").lower()
	if "/hrms" in ref or (path or "").startswith("/hrms"):
		if "capacitor" in ua or "; wv)" in ua or "customhr" in ua:
			return "Android"
		return "Mobile PWA"
	if "/app/" in ref or "/desk" in ref:
		return "Desk"
	if (path or "").startswith("/api/"):
		return "API"
	return "Desk"


def classify_activity(
	action: str,
	path: str = "",
	reference_doctype: str = "",
	status_code: int = 200,
	error_type: str = "",
	response_summary: dict | None = None,
) -> tuple[str, str]:
	haystack = f"{action} {path} {reference_doctype} {error_type}".lower()
	category = "System"
	if any(k in haystack for k in ("login", "logout", "password", "auth", "oauth", "session")):
		category = "Auth"
	elif "face" in haystack or "employee face profile" in haystack:
		category = "Face"
	elif any(k in haystack for k in ("location", "geofence", "gps", "radius", "shift location")):
		category = "Location"
	elif "grooming" in haystack:
		category = "Grooming"
	elif "driver" in haystack or "laporan posisi driver" in haystack:
		category = "Driver"
	elif any(k in haystack for k in ("overtime", "lembur")):
		category = "Overtime"
	elif any(k in haystack for k in ("leave", "cuti", "izin", "holiday")):
		category = "Leave"
	elif any(k in haystack for k in ("payroll", "salary", "advance", "pph", "bpjs", "thr")):
		category = "Payroll"
	elif any(k in haystack for k in ("checkin", "attendance", "shift", "outlet", "roster")):
		category = "Attendance"
	elif any(k in haystack for k in ("email", "communication", "notification", "whatsapp", "sendmail", "contract_notifications")):
		category = "Communication"
	elif any(k in haystack for k in ("savedocs", "apply_workflow", "resource:", "document:", "upload_file")):
		category = "Document"

	level = "Info"
	if status_code >= 400 or error_type:
		level = "Error"
	elif isinstance(response_summary, dict):
		if response_summary.get("valid") is False or response_summary.get("allowed") is False:
			level = "Warning"
	return category, level


def _strip_html(text: str) -> str:
	cleaned = HTML_TAG_RE.sub(" ", str(text or ""))
	return re.sub(r"\s+", " ", cleaned).strip()


def extract_response_info(response) -> dict:
	info = {"error_type": "", "error_message": "", "summary_data": {}}
	if response is None:
		return info
	content_type = (getattr(response, "content_type", "") or "").lower()
	if "json" not in content_type:
		return info
	try:
		raw = response.get_data()
	except Exception:
		return info
	if not raw or len(raw) > MAX_RESPONSE_PARSE_BYTES:
		return info
	try:
		payload = json.loads(raw.decode("utf-8", errors="replace"))
	except Exception:
		return info
	if not isinstance(payload, dict):
		return info

	exc_type = str(payload.get("exc_type") or "")
	messages = []
	raw_server_msgs = payload.get("_server_messages")
	if isinstance(raw_server_msgs, str) and raw_server_msgs:
		try:
			parsed_msgs = json.loads(raw_server_msgs)
			if isinstance(parsed_msgs, list):
				for item in parsed_msgs:
					try:
						obj = json.loads(item) if isinstance(item, str) else item
						if isinstance(obj, dict) and obj.get("message"):
							messages.append(_strip_html(obj["message"]))
						elif item:
							messages.append(_strip_html(item))
					except Exception:
						messages.append(_strip_html(item))
		except Exception:
			messages.append(_strip_html(raw_server_msgs))

	if not messages and payload.get("exception"):
		messages.append(_strip_html(payload["exception"]))
	elif not messages and isinstance(payload.get("message"), str) and (getattr(response, "status_code", 200) >= 400):
		messages.append(_strip_html(payload["message"]))

	info["error_type"] = exc_type[:140]
	info["error_message"] = "\n".join(m for m in messages if m)[:4000]

	msg = payload.get("message")
	summary_data = {}
	if isinstance(msg, dict):
		for key in ("name", "doctype", "status", "log_type", "shift", "valid", "allowed", "reason", "message", "face_score", "replayed", "review_status"):
			if key in msg and msg[key] not in (None, ""):
				summary_data[key] = sanitize_value(msg[key], key=key)
	elif isinstance(msg, str) and msg:
		summary_data["message"] = msg[:300]
	elif isinstance(payload.get("docs"), list) and payload["docs"]:
		first = payload["docs"][0]
		if isinstance(first, dict):
			if first.get("doctype"):
				summary_data["doctype"] = first["doctype"]
			if first.get("name"):
				summary_data["name"] = first["name"]
	info["summary_data"] = summary_data
	return info


def extract_reference(action: str, path: str, form_dict: dict | None, response_info: dict | None) -> tuple[str, str]:
	form = form_dict or {}
	resp_summary = (response_info or {}).get("summary_data") or {}
	ref_dt = str(resp_summary.get("doctype") or form.get("doctype") or form.get("dt") or "")
	ref_name = str(resp_summary.get("name") or form.get("docname") or form.get("dn") or form.get("name") or "")

	if not ref_dt and isinstance(form.get("doc"), str):
		try:
			doc_obj = json.loads(form["doc"])
			if isinstance(doc_obj, dict):
				ref_dt = str(doc_obj.get("doctype") or "")
				ref_name = str(doc_obj.get("name") or ref_name)
		except Exception:
			pass

	if not ref_dt and path.startswith("/api/resource/"):
		parts = [unquote(p) for p in path[len("/api/resource/") :].split("/") if p]
		if parts:
			ref_dt = parts[0]
		if len(parts) > 1 and not ref_name:
			ref_name = parts[1]
	elif not ref_dt and path.startswith("/api/v2/document/"):
		parts = [unquote(p) for p in path[len("/api/v2/document/") :].split("/") if p]
		if parts:
			ref_dt = parts[0]
		if len(parts) > 1 and not ref_name:
			ref_name = parts[1]

	if not ref_dt:
		low = (action or "").lower()
		if "checkin" in low or "face_checkin" in low:
			ref_dt = "Employee Checkin"
		elif "grooming" in low:
			ref_dt = "Grooming Check"
		elif "driver_report" in low:
			ref_dt = "Laporan Posisi Driver"
		elif "overtime" in low:
			ref_dt = "Overtime Request"

	return ref_dt[:140], ref_name[:140]


def build_summary(action: str, http_method: str, status_code: int, ref_dt: str, ref_name: str, response_info: dict) -> str:
	err_msg = (response_info or {}).get("error_message") or ""
	err_type = (response_info or {}).get("error_type") or ""
	short_action = action.split(".")[-1] if "." in action else (action or http_method)
	target = f" ({ref_dt}: {ref_name})" if ref_dt and ref_name else (f" ({ref_dt})" if ref_dt else "")
	if status_code >= 400 or err_type:
		first_line = err_msg.splitlines()[0] if err_msg else (err_type or f"HTTP {status_code}")
		return f"{short_action}{target} gagal [{status_code}]: {first_line}"[:300]
	resp_data = (response_info or {}).get("summary_data") or {}
	if resp_data.get("valid") is False:
		return f"{short_action}{target} ditolak: {resp_data.get('message') or resp_data.get('reason') or 'invalid'}"[:300]
	if resp_data.get("allowed") is False:
		return f"{short_action}{target} dibatasi: {resp_data.get('reason') or 'not allowed'}"[:300]
	return f"{http_method} {short_action}{target} [{status_code}]"[:300]


def _resolve_employee_for_user(user: str) -> tuple[str, str]:
	if not user or user == "Guest":
		return "", ""
	cache_key = f"custom_hr:user_emp:{user}"
	cached = frappe.cache.get_value(cache_key)
	if isinstance(cached, dict):
		return cached.get("name", ""), cached.get("employee_name", "")
	row = frappe.db.get_value("Employee", {"user_id": user}, ["name", "employee_name"], as_dict=True) or {}
	result = {"name": row.get("name", ""), "employee_name": row.get("employee_name", "")}
	frappe.cache.set_value(cache_key, result, expires_in_sec=300)
	return result["name"], result["employee_name"]


def _table_ready() -> bool:
	if getattr(frappe.flags, "in_install", False) or getattr(frappe.flags, "in_migrate", False):
		return False
	if getattr(frappe.flags, "in_test", False) and not getattr(frappe.flags, "enable_activity_audit_in_test", False):
		return False
	ready = frappe.cache.get_value("custom_hr:activity_log_table_ready")
	if ready is None:
		ready = bool(frappe.db.table_exists("HRM User Activity Log"))
		if ready:
			frappe.cache.set_value("custom_hr:activity_log_table_ready", True, expires_in_sec=600)
	return bool(ready)


def _get_trace_id() -> str:
	try:
		import frappe.monitor

		return str(frappe.monitor.get_trace_id() or "")
	except Exception:
		return ""


def _persist_activity_entry(entry: dict) -> None:
	try:
		if not getattr(frappe.local, "db", None):
			return
		doc = frappe.get_doc({"doctype": "HRM User Activity Log", **entry})
		doc.flags.ignore_permissions = True
		doc.insert(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		try:
			frappe.db.rollback()
		except Exception:
			pass
		try:
			frappe.logger("custom_hr_activity").error("Failed to persist user activity log", exc_info=True)
		except Exception:
			pass


def record_activity_entry(entry: dict, defer: bool = False, request=None) -> str | None:
	if defer and request is not None and getattr(request, "after_response", None) is not None:
		request.after_response.add(lambda payload=dict(entry): _persist_activity_entry(payload))
		return None
	doc = frappe.get_doc({"doctype": "HRM User Activity Log", **entry})
	doc.flags.ignore_permissions = True
	doc.insert(ignore_permissions=True)
	return doc.name


def before_request() -> None:
	frappe.local._hrm_activity_start = time.perf_counter()


def after_request(response=None, request=None) -> None:
	try:
		if not request or not response or not _table_ready():
			return
		path = getattr(request, "path", "") or ""
		http_method = getattr(request, "method", "GET") or "GET"
		status_code = cint(getattr(response, "status_code", 200))
		form_dict = dict(getattr(frappe.local, "form_dict", {}) or {})
		action = extract_action(path, form_dict)
		if not should_capture_request(http_method, path, action, status_code):
			return

		user = getattr(getattr(frappe.local, "session", None), "user", None) or "Guest"
		if user == "Guest" and status_code < 400 and "login" not in action.lower():
			return

		resp_info = extract_response_info(response)
		ref_dt, ref_name = extract_reference(action, path, form_dict, resp_info)
		headers = getattr(request, "headers", {}) or {}
		referer = headers.get("Referer", "")
		if not is_hrm_request(action=action, path=path, referer=referer, reference_doctype=ref_dt, form_dict=form_dict):
			return

		category, level = classify_activity(
			action=action,
			path=path,
			reference_doctype=ref_dt,
			status_code=status_code,
			error_type=resp_info["error_type"],
			response_summary=resp_info["summary_data"],
		)
		source = detect_source(
			path=path,
			referer=referer,
			user_agent=headers.get("User-Agent", ""),
			explicit_source=headers.get("X-Custom-HR-Source"),
		)
		started = getattr(frappe.local, "_hrm_activity_start", None)
		duration_ms = int((time.perf_counter() - started) * 1000) if started else 0
		emp_id, emp_name = _resolve_employee_for_user(user)
		db_user = user if (user != "Guest" and frappe.db.exists("User", user)) else None

		entry = {
			"event_time": now_datetime(),
			"user": db_user,
			"employee": emp_id or None,
			"employee_name": emp_name,
			"source": source,
			"category": category,
			"level": level,
			"action": action[:140],
			"http_method": http_method[:16],
			"http_status": status_code,
			"duration_ms": duration_ms,
			"request_path": path[:140],
			"reference_doctype": ref_dt,
			"reference_name": ref_name,
			"trace_id": _get_trace_id()[:140],
			"request_id": str(form_dict.get("request_id") or "")[:140],
			"ip_address": (getattr(frappe.local, "request_ip", None) or headers.get("X-Forwarded-For", "").split(",")[0].strip())[:140],
			"user_agent": (headers.get("User-Agent", "") or "")[:500],
			"summary": build_summary(action, http_method, status_code, ref_dt, ref_name, resp_info),
			"error_type": resp_info["error_type"],
			"error_message": resp_info["error_message"],
			"request_payload": safe_json_dumps(form_dict),
			"response_summary": safe_json_dumps(resp_info["summary_data"]),
			"client_metadata": "",
		}
		record_activity_entry(entry, defer=True, request=request)
	except Exception:
		try:
			frappe.logger("custom_hr_activity").error("after_request audit hook failed", exc_info=True)
		except Exception:
			pass


def get_retention_days() -> int:
	configured = cint(frappe.conf.get("custom_hr_activity_log_retention_days"))
	return configured if configured >= 7 else DEFAULT_RETENTION_DAYS


def purge_old_activity_logs(retention_days: int | None = None) -> int:
	if not frappe.db.table_exists("HRM User Activity Log"):
		return 0
	days = cint(retention_days) if retention_days is not None else get_retention_days()
	if days < 1:
		return 0
	cutoff = add_days(now_datetime(), -days)
	deleted_total = 0
	# Delete in bounded batches so the daily retention job never holds long table locks.
	while True:
		names = frappe.get_all(
			"HRM User Activity Log",
			filters={"event_time": ["<", cutoff]},
			pluck="name",
			limit_page_length=PURGE_BATCH_SIZE,
		)
		if not names:
			break
		frappe.db.delete("HRM User Activity Log", {"name": ["in", names]})
		frappe.db.commit()
		deleted_total += len(names)
		if len(names) < PURGE_BATCH_SIZE:
			break
	return deleted_total
