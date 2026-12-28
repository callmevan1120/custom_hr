# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

import json
import re
import time
from urllib.parse import unquote

import frappe
from frappe.utils import add_days, cint, now_datetime

DEFAULT_RETENTION_DAYS = 90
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
		"frappe.desk.form.load.getdoctype",
		"frappe.desk.form.load.get_docinfo",
		"frappe.desk.form.utils.validate_link",
		"frappe.desk.link_preview.get_preview_data",
		"frappe.desk.notifications.get_notifications",
		"frappe.desk.desktop.get_workspace_sidebar_items",
		"frappe.desk.desktop.get_wspace_sidebar_items",
		"frappe.desk.desktop.get_desktop_page",
		"frappe.desk.listview.get_list_settings",
		"frappe.desk.query_report.run",
		"frappe.desk.query_report.get_script",
		"frappe.client.get_list",
		"frappe.client.get_count",
		"frappe.client.get_value",
		"frappe.client.get",
		"frappe.client.get_doc_permissions",
		"frappe.client.validate_link",
		"frappe.core.doctype.user.user.get_all_roles",
		"frappe.model.db_query.get_list",
		"frappe.model.workflow.get_transitions",
		"frappe.realtime.get_user_info",
		"frappe.desk.page.setup_wizard.setup_wizard.load_messages",
		"frappe.translate.get_all_translations",
		"frappe.model.utils.user_settings.save",
		"custom_hr.hrm.doctype.hrm_user_activity_log.hrm_user_activity_log.check_integrity",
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

# Short RPC method name patterns that are read-only fetches (often sent as POST by Frappe Desk & frappe-ui).
READ_ONLY_SHORT_PREFIXES = (
	"get_",
	"list_",
	"fetch_",
	"search_",
	"are_",
	"is_",
	"has_",
	"can_",
	"check_",
	"preview_",
	"load_",
	"count_",
	"validate_link",
)
READ_ONLY_SHORT_SUFFIXES = (
	"_query",
	"_summary",
	"_status",
	"_context",
	"_options",
	"_filters",
	"_timeline",
	"_gallery",
	"_preview",
)
READ_ONLY_SHORT_EXACT = frozenset(
	{
		"get",
		"getdoc",
		"getdoctype",
		"get_data",
		"get_list",
		"get_value",
		"get_count",
		"search_link",
		"has_permission",
		"run",
		"compare",
		"preflight",
		"ping",
	}
)

TRACKED_GET_METHODS = frozenset(
	{
		"custom_hr.api.checkin.validate_checkin_location",
		"custom_hr.services.rekap_lembur.export_rekap_lembur_excel",
		"custom_hr.api.payroll_thr.export_thr_excel",
		"frappe.desk.query_report.export_query",
		"frappe.utils.print_format.download_pdf",
		"hrms.api._download_pdf",
	}
)

# Read/check actions that should only be persisted when they produce a Warning or Error (never routine HTTP 200 Info).
ISSUE_ONLY_ACTIONS = frozenset(
	{
		"custom_hr.api.checkin.validate_checkin_location",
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


def is_read_only_action(action: str) -> bool:
	act = (action or "").strip()
	if not act:
		return True
	if act in TRACKED_GET_METHODS:
		return False
	if act in NOISY_READ_METHODS:
		return True
	# REST resource/document endpoints (POST/PUT/PATCH/DELETE) are real document mutations, not read RPCs.
	if act.startswith(("resource:", "document:")):
		return False
	short = act.rsplit(".", 1)[-1].lower()
	if short in READ_ONLY_SHORT_EXACT:
		return True
	if short.startswith(READ_ONLY_SHORT_PREFIXES) or short.endswith(READ_ONLY_SHORT_SUFFIXES):
		return True
	return False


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
		if is_read_only_action(action):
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


CATEGORY_LABELS = {
	"Auth": "Login & Akun",
	"Attendance": "Absensi",
	"Face": "Verifikasi Wajah",
	"Location": "Lokasi / GPS",
	"Grooming": "Grooming",
	"Driver": "Laporan Driver",
	"Leave": "Cuti & Izin",
	"Overtime": "Lembur",
	"Payroll": "Gaji / Payroll",
	"Document": "Dokumen",
	"Communication": "Notifikasi & Email",
	"Client Error": "Kendala Aplikasi HP",
	"System": "Sistem",
}

LEVEL_LABELS = {
	"Error": "Masalah",
	"Warning": "Peringatan",
	"Info": "Berhasil / Info",
}

SOURCE_LABELS = {
	"Android": "Aplikasi Android",
	"Mobile PWA": "Aplikasi Web HP",
	"Desk": "Web Admin (Desk)",
	"API": "Integrasi API",
	"System": "Sistem Otomatis",
}

DOCTYPE_LABELS = {
	"Employee Checkin": "Absensi (Check-in/Out)",
	"Attendance": "Data Kehadiran",
	"Attendance Request": "Pengajuan Koreksi Absensi",
	"Leave Application": "Pengajuan Cuti / Izin",
	"Leave Allocation": "Kuota Cuti",
	"Overtime Request": "Pengajuan Lembur",
	"Overtime List": "Daftar Lembur",
	"Grooming Check": "Cek Grooming",
	"Laporan Posisi Driver": "Laporan Posisi Driver",
	"Salary Slip": "Slip Gaji",
	"Payroll Entry": "Proses Gaji (Payroll)",
	"Additional Salary": "Tambahan / Potongan Gaji",
	"Salary Structure Assignment": "Penetapan Struktur Gaji",
	"Salary Structure": "Struktur Gaji",
	"Employee Advance": "Kasbon Karyawan",
	"Employee Face Profile": "Profil Wajah Karyawan",
	"Shift Request": "Pengajuan Shift",
	"Shift Assignment": "Jadwal Shift",
	"Shift Type": "Pengaturan Shift",
	"Employee": "Data Karyawan",
	"Outlet": "Data Outlet",
	"Department": "Data Departemen",
	"Designation": "Jabatan",
	"HR Settings": "Pengaturan HR",
	"Payroll Settings": "Pengaturan Payroll",
	"Perjalanan Dinas": "Perjalanan Dinas",
	"Travel Request": "Perjalanan Dinas (Travel Request)",
	"Email Queue": "Antrean Email",
	"WhatsApp Message": "Pesan WhatsApp",
	"Notification Log": "Notifikasi",
	"Contract Notification Log": "Pengingat Kontrak",
	"HRM User Activity Log": "Log Aktivitas HRM",
}

ROUTE_LABELS = {
	"/home": "Halaman Utama",
	"/login": "Halaman Login",
	"/forgot-password": "Halaman Lupa Password",
	"/change-password": "Halaman Ganti Password",
	"/dashboard/attendance": "Menu Absensi",
	"/dashboard/leaves": "Menu Cuti & Izin",
	"/dashboard/salary-slips": "Menu Slip Gaji",
	"/dashboard/expense-claims": "Menu Klaim Biaya",
	"/grooming": "Menu Grooming",
	"/overtime": "Menu Lembur",
	"/driver-report": "Menu Laporan Posisi Driver",
	"/profile": "Halaman Profil",
	"/settings": "Halaman Pengaturan",
	"/notifications": "Halaman Notifikasi",
}

ACTION_DESCRIPTIONS = {
	# Client / Mobile events
	"client.gps_launch_check_failed": "memeriksa GPS saat membuka aplikasi",
	"client.gps_unsupported": "mengambil lokasi GPS dari perangkat",
	"client.gps_error": "mengambil lokasi GPS untuk absen",
	"client.location_verify_failed": "memverifikasi jarak lokasi GPS terhadap outlet/kantor",
	"client.checkin_context_failed": "memuat status absensi (shift & jadwal) di aplikasi",
	"client.checkin_open_blocked": "membuka tombol absen (Check-in / Check-out)",
	"client.checkin_submit_failed": "mengirim data absen (Check-in / Check-out)",
	"client.network_error": "menghubungi server dari aplikasi",
	"client.non_json_response": "menerima balasan server di aplikasi",
	"client.http_non_json_error": "menghubungi server dari aplikasi",
	"client.vue_error": "membuka atau menjalankan tampilan aplikasi",
	"client.window_error": "menjalankan skrip di aplikasi",
	"client.unhandled_rejection": "memproses permintaan di aplikasi",
	# Server endpoints (short names)
	"face_checkin": "melakukan absen dengan verifikasi wajah",
	"enroll_face": "mendaftarkan foto wajah karyawan",
	"reset_face": "mengatur ulang (reset) data wajah karyawan",
	"submit_checkin": "mengirim absen (Check-in / Check-out)",
	"validate_checkin_location": "mengecek lokasi GPS sebelum absen",
	"get_checkin_context": "memuat jadwal dan status absen hari ini",
	"submit_grooming": "mengirim foto Grooming",
	"review_grooming": "meninjau hasil Grooming karyawan",
	"review_grooming_kuku": "meninjau hasil Grooming kuku",
	"recheck_grooming": "meminta pengecekan ulang Grooming",
	"submit_driver_report": "mengirim Laporan Posisi Driver",
	"review_driver_report": "meninjau Laporan Posisi Driver",
	"create_leave_with_attachments": "mengajukan Cuti / Izin beserta lampiran",
	"decide_approval": "menyetujui atau menolak pengajuan",
	"update_overtime_hours": "mengubah jam lembur",
	"create_payroll_entry": "membuat Payroll Entry (proses gaji)",
	"submit_payroll_entry": "menyetujui (submit) Slip Gaji",
	"save_period_input": "menyimpan input tambahan/potongan gaji",
	"save_thr": "menyimpan perhitungan THR",
	"create_intercompany_journal": "membuat jurnal transfer gaji antar-perusahaan",
	"bulk_deduct_from_salary": "memotong kasbon ke gaji secara massal",
	"compare": "mencocokkan gaji dengan file Excel",
	"apply": "menerapkan nilai gaji dari file Excel",
	"sync_outlets_from_companies": "menyinkronkan daftar Outlet dari Company",
	"provision_outlet": "menyiapkan pengaturan karyawan Outlet",
	"set_shift_outlets": "mengatur shift pada Outlet",
	"has_permission": "memeriksa hak akses halaman",
	"login": "masuk (login) ke aplikasi",
	"logout": "keluar (logout) dari aplikasi",
	"savedocs": "menyimpan dokumen",
	"apply_workflow": "memproses persetujuan (workflow) dokumen",
	"upload_file": "mengunggah file / foto lampiran",
	"export_query": "mengekspor laporan",
	"download_pdf": "mengunduh file PDF",
	"_download_pdf": "mengunduh Slip Gaji PDF",
	"check_integrity": "memeriksa keaslian catatan log",
}

HTTP_PLAIN_MESSAGES = {
	400: "Data yang dikirim tidak lengkap atau formatnya tidak sesuai.",
	401: "Sesi login sudah berakhir atau akun belum masuk.",
	403: "Akun tidak memiliki hak akses (izin) untuk melakukan tindakan ini.",
	404: "Data atau halaman yang diminta tidak ditemukan di server.",
	408: "Waktu tunggu koneksi ke server habis (timeout).",
	413: "Ukuran foto atau file yang dikirim terlalu besar.",
	417: "Data ditolak oleh aturan validasi sistem.",
	429: "Terlalu banyak percobaan dalam waktu singkat.",
	500: "Terjadi gangguan teknis di dalam server.",
	502: "Server sementara tidak dapat dijangkau (gangguan jaringan/gateway).",
	503: "Layanan server sedang sibuk atau dalam pemeliharaan.",
	504: "Server terlalu lama merespons (timeout).",
}


MONTH_NAMES_ID = (
	"",
	"Jan",
	"Feb",
	"Mar",
	"Apr",
	"Mei",
	"Jun",
	"Jul",
	"Agu",
	"Sep",
	"Okt",
	"Nov",
	"Des",
)

TRACEBACK_CMD_RE = re.compile(r"(?:/api/method/|cmd\s*=\s*['\"])([A-Za-z0-9_.-]+)")
EXCEPTION_PREFIX_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Warning):\s*(.+)$")


def _format_plain_time(event_time) -> str:
	raw = str(event_time or "").strip()
	if not raw:
		return "-"
	m = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:[ T](\d{2}:\d{2}(?::\d{2})?))?", raw)
	if not m:
		return raw
	year, month_i, day, clock = m.group(1), int(m.group(2)), int(m.group(3)), m.group(4) or ""
	month_name = MONTH_NAMES_ID[month_i] if 1 <= month_i <= 12 else m.group(2)
	return f"{day:02d} {month_name} {year}, pukul {clock}" if clock else f"{day:02d} {month_name} {year}"


def _extract_action_from_traceback(traceback_text: str) -> str:
	if not traceback_text:
		return ""
	m = TRACEBACK_CMD_RE.search(traceback_text)
	if m:
		return m.group(1).strip()
	if "query_report.py" in traceback_text:
		return "frappe.desk.query_report.run"
	return ""


def _extract_clean_error_line(error_message: str, *, fallback: str = "") -> str:
	"""Pick the human-readable line from an error message or Python/Frappe traceback."""
	text = _strip_html(error_message or "")
	if not text:
		return _strip_html(fallback)[:260]
	raw_lines = [ln for ln in str(error_message or "").splitlines() if ln.strip()]
	if raw_lines and raw_lines[0].strip().lower().startswith("traceback"):
		# Only trust the last line if it is an unindented exception line (not a truncated local-var dump).
		last_raw = raw_lines[-1]
		if not last_raw.startswith((" ", "\t")):
			last = _strip_html(last_raw)
			m = EXCEPTION_PREFIX_RE.match(last)
			return (m.group(1) if m else last)[:260]
		# Fall back to Error Log's method/title when the traceback was truncated mid-variables.
		fb = _strip_html(fallback)
		if fb:
			m = EXCEPTION_PREFIX_RE.match(fb)
			return (m.group(1) if m else fb)[:260]
		return ""
	for line in raw_lines:
		cleaned = _strip_html(line)
		if cleaned and not cleaned.lower().startswith(("traceback", 'file "')):
			m = EXCEPTION_PREFIX_RE.match(cleaned)
			return (m.group(1) if m else cleaned)[:260]
	return text[:260]


def _with_data_prefix(verb: str, target: str) -> str:
	if not target:
		return f"{verb} data dokumen"
	if target.lower().startswith("data "):
		return f"{verb} {target}"
	return f"{verb} data {target}"


def _route_label(route: str) -> str:
	clean = (route or "").strip()
	if not clean:
		return ""
	clean_path = clean.split("?")[0].rstrip("/") or "/"
	if clean_path.startswith("/hrms/"):
		clean_path = clean_path[len("/hrms") :]
	if clean_path in ROUTE_LABELS:
		return ROUTE_LABELS[clean_path]
	for prefix, label in ROUTE_LABELS.items():
		if prefix != "/home" and clean_path.startswith(prefix + "/"):
			return label
	return ""


def _describe_when_doing(event: dict) -> str:
	action = str(event.get("action") or "").strip()
	stream = str(event.get("stream") or "").strip()
	ref_dt = str(event.get("reference_doctype") or "").strip()
	ref_name = str(event.get("reference_name") or "").strip()
	detail = event.get("detail") if isinstance(event.get("detail"), dict) else {}
	cmeta = detail.get("client_metadata") if isinstance(detail.get("client_metadata"), dict) else {}
	route = str(event.get("client_route") or detail.get("client_route") or cmeta.get("route") or "").strip()
	req_payload = detail.get("request_payload") if isinstance(detail.get("request_payload"), dict) else {}

	tb_text = str(detail.get("traceback") or event.get("error_message") or "")
	if stream == "error_log":
		inferred = _extract_action_from_traceback(tb_text)
		if inferred:
			action = inferred
		elif action.lower().startswith("report execution failed for:"):
			report_name = action.split(":", 1)[1].strip()
			return f"Saat membuka laporan {report_name}" if report_name else "Saat membuka laporan"

	dt_label = DOCTYPE_LABELS.get(ref_dt, ref_dt)
	target = f"{dt_label} ({ref_name})" if dt_label and ref_name and ref_name != ref_dt else dt_label
	low_act = action.lower()
	short = action.split(".")[-1] if "." in action else action

	base = ""
	if action in ACTION_DESCRIPTIONS:
		base = ACTION_DESCRIPTIONS[action]
	elif short in ACTION_DESCRIPTIONS:
		base = ACTION_DESCRIPTIONS[short]
	elif low_act == "frappe.desk.query_report.run":
		base = "membuka laporan"
	elif low_act == "frappe.model.utils.user_settings.save":
		base = "menyimpan pengaturan tampilan layar"
	elif low_act.startswith("resource:") or low_act.startswith("document:"):
		method = str(event.get("http_method") or "").upper()
		verb = {"POST": "membuat", "PUT": "mengubah", "PATCH": "mengubah", "DELETE": "menghapus"}.get(method, "mengakses")
		base = _with_data_prefix(verb, target)
	elif stream == "version" or low_act.startswith("edit:"):
		base = _with_data_prefix("mengubah", target)
	elif stream == "comment" or low_act.startswith("comment:"):
		ctype = str(detail.get("comment_type") or (action.split(":", 1)[1] if ":" in action else "")).strip().lower()
		comment_verbs = {
			"attachment": "melampirkan file pada",
			"attachment removed": "menghapus lampiran pada",
			"deleted": "menghapus",
			"workflow": "memproses persetujuan (workflow) pada",
			"shared": "membagikan akses",
			"edit": "mengubah",
			"assigned": "menugaskan",
			"created": "membuat",
		}
		verb = comment_verbs.get(ctype, "menambahkan catatan pada")
		base = f"{verb} {target or 'dokumen'}"
	elif stream == "access":
		report = detail.get("report_name") or dt_label or "data"
		base = f"membuka atau mengekspor {report}"
	elif stream == "email" or low_act.startswith("email:"):
		base = f"mengirim email notifikasi terkait {target or 'HRM'}"
	elif stream == "communication":
		base = f"mengirim/menerima komunikasi terkait {target or 'HRM'}"
	elif stream == "notification" or low_act.startswith("notification:"):
		base = f"mengirim notifikasi aplikasi terkait {target or 'HRM'}"
	elif stream == "contract_notification" or low_act.startswith("contract_reminder:"):
		base = f"mengirim pengingat masa kontrak untuk {target or 'karyawan'}"
	elif stream == "whatsapp" or low_act.startswith("whatsapp:"):
		base = f"mengirim/menerima pesan WhatsApp terkait {target or 'HRM'}"
	elif stream == "activity" or low_act in ("login", "logout"):
		op = str(detail.get("operation") or action or "").lower()
		if "logout" in op:
			base = "keluar (logout) dari aplikasi"
		elif "login" in op:
			base = "masuk (login) ke aplikasi"
		else:
			base = f"melakukan aktivitas akun ({action or 'sistem'})"
	elif stream == "error_log":
		base = f"sistem memproses {target or 'permintaan di server'}"
	else:
		cat_label = CATEGORY_LABELS.get(str(event.get("category") or ""), "sistem HRM")
		base = f"menggunakan fitur {cat_label}"
		if target:
			base = f"{base} ({target})"

	if short in ("submit_checkin", "face_checkin") and req_payload.get("log_type") in ("IN", "OUT"):
		log_label = "Check-in (Masuk)" if req_payload["log_type"] == "IN" else "Check-out (Pulang)"
		base = f"{base} — {log_label}"
	elif short in ("savedocs", "apply_workflow", "upload_file") and target:
		base = f"{base} {target}"
	elif target and target not in base and short not in ("submit_checkin", "face_checkin", "validate_checkin_location"):
		base = f"{base} — {target}"

	page_name = _route_label(route)
	if page_name and page_name.lower() not in base.lower():
		return f"Saat {base} di {page_name}"
	return f"Saat {base}"


def _diagnose_issue(event: dict, when_doing: str) -> tuple[str, str, str]:
	"""Return (what, problem, hint) in plain Indonesian for Error/Warning events."""
	action = str(event.get("action") or "").strip()
	low_act = action.lower()
	err_type = str(event.get("error_type") or "").strip()
	raw_error = str(event.get("error_message") or "")
	detail = event.get("detail") if isinstance(event.get("detail"), dict) else {}
	tb_text = str(detail.get("traceback") or raw_error)
	fallback_msg_src = action if str(event.get("stream") or "") == "error_log" else ""
	err_msg = _extract_clean_error_line(tb_text or raw_error, fallback=fallback_msg_src)
	summary = str(event.get("summary") or "").strip()
	status = cint(event.get("http_status"))
	cmeta = detail.get("client_metadata") if isinstance(detail.get("client_metadata"), dict) else {}
	hay = f"{action} {err_type} {err_msg} {summary}".lower()

	def with_reason(explanation: str) -> str:
		if err_msg and err_msg.lower() not in explanation.lower():
			return f"{explanation} Pesan sistem: \"{err_msg}\"."
		return explanation

	if "get_current_employee_info().get" in tb_text or ("nonetype" in hay and "get_current_employee" in tb_text):
		return (
			"Akun belum terhubung ke data Karyawan (Employee) aktif",
			"Pengguna membuka fitur absensi/karyawan, tetapi akun login-nya belum dihubungkan ke data Karyawan (Employee) yang berstatus Active.",
			"Buka menu Employee, cari nama karyawan tersebut, lalu isi field User ID dan pastikan statusnya Active.",
		)

	if low_act in ("client.gps_error", "client.gps_unsupported", "client.gps_launch_check_failed") or any(
		k in hay for k in ("geolocation", "gps belum", "izin lokasi", "location permission", "lokasi belum didapat")
	):
		return (
			"Gagal membaca lokasi GPS dari HP karyawan",
			with_reason("Aplikasi tidak mendapatkan titik lokasi GPS (izin lokasi belum diberikan, GPS mati, atau sinyal GPS lemah)."),
			"Minta karyawan menyalakan GPS/Lokasi di HP, izinkan akses lokasi untuk aplikasi, lalu coba ulang di area terbuka.",
		)

	if "radius" in hay or "geofence" in hay or "checkinradiusexceeded" in hay or "di luar" in hay or "diluar" in hay:
		return (
			"Absen ditolak karena posisi di luar area outlet/kantor",
			with_reason("Lokasi GPS karyawan terdeteksi berada di luar batas radius lokasi yang diperbolehkan."),
			"Pastikan karyawan sudah berada di dalam area outlet/kantor dan akurasi GPS HP sudah stabil, atau cek pengaturan radius di Data Outlet.",
		)

	if any(k in hay for k in ("face", "wajah")) and any(
		k in hay for k in ("tidak cocok", "mismatch", "not match", "score", "belum terdaftar", "not enrolled", "verification required", "verifikasi wajah")
	):
		return (
			"Verifikasi wajah gagal",
			with_reason("Foto wajah yang diambil tidak cocok dengan data wajah terdaftar atau karyawan belum mendaftar wajah."),
			"Minta karyawan foto ulang di tempat terang tanpa masker/kacamata. Jika tetap gagal, lakukan Reset Face di Data Karyawan agar bisa daftar wajah ulang.",
		)

	if low_act == "client.non_json_response" or (
		status == 401 or "authenticationerror" in hay or "session expired" in hay or "login" in str(cmeta.get("final_url") or "").lower()
	):
		return (
			"Sesi login berakhir atau aplikasi perlu login ulang",
			with_reason("Server meminta login ulang atau mengembalikan halaman login alih-alih data yang diharapkan."),
			"Minta pengguna keluar lalu masuk (login) ulang di aplikasi, atau muat ulang halaman lalu coba kembali.",
		)

	if low_act == "client.network_error" or cmeta.get("online") is False or any(
		k in hay for k in ("failed to fetch", "networkerror", "network error", "offline", "err_internet", "timed out", "timeout")
	) or status in (408, 502, 503, 504):
		return (
			"Koneksi internet terputus atau server tidak merespons",
			with_reason(HTTP_PLAIN_MESSAGES.get(status, "HP/komputer kehilangan koneksi internet atau jaringan terlalu lambat saat menghubungi server.")),
			"Pastikan koneksi internet stabil (coba pindah Wi-Fi/data seluler) lalu tunggu beberapa detik dan ulangi.",
		)

	if status == 403 or "permissionerror" in hay or "not permitted" in hay or "tidak memiliki izin" in hay:
		return (
			"Akses ditolak karena akun tidak memiliki izin",
			with_reason(HTTP_PLAIN_MESSAGES[403]),
			"Periksa Role / hak akses akun atau pastikan karyawan/outlet berada dalam cakupan wewenang pengguna ini.",
		)

	if "authfailed" in hay or ("login" in low_act and status >= 400):
		return (
			"Gagal masuk (login) ke akun",
			with_reason("Username/email atau kata sandi salah, atau akun sedang tidak aktif."),
			"Pastikan username dan password benar, atau cek status aktif akun User di menu User.",
		)

	if low_act == "client.checkin_open_blocked" or any(
		k in hay for k in ("already checked in", "sudah check in", "checkout", "check-out", "batas waktu", "expired", "belum dibuka")
	):
		return (
			"Absensi tidak diizinkan pada waktu ini",
			with_reason("Aturan jam absen tidak terpenuhi (misalnya sudah pernah Check-in, belum waktunya Check-out, atau batas waktu sudah lewat)."),
			"Cek jadwal shift dan riwayat Check-in hari ini. Jika memang terlewat, gunakan Pengajuan Koreksi Absensi (Attendance Request).",
		)

	if "email" in low_act or "emailerror" in hay or "contractreminderfailed" in hay:
		return (
			"Gagal mengirim email notifikasi",
			with_reason("Sistem gagal mengirimkan email ke penerima."),
			"Periksa alamat email penerima di Data Karyawan dan cek pengaturan Email Account di server.",
		)

	if "whatsapp" in low_act or "whatsappfailed" in hay:
		return (
			"Gagal mengirim pesan WhatsApp",
			with_reason("Pesan WhatsApp tidak terkirim ke nomor tujuan."),
			"Pastikan nomor HP karyawan aktif di WhatsApp dan koneksi layanan WhatsApp sedang terhubung.",
		)

	if any(k in hay for k in ("kolom nip tidak ditemukan", "kolom nama tidak ditemukan", "tidak bisa dibaca sebagai excel", "tidak ada di file")):
		return (
			"Format file Excel gaji tidak sesuai",
			with_reason("File Excel yang diunggah tidak memiliki kolom/sheet yang diharapkan untuk pencocokan gaji."),
			"Pastikan file Excel berformat .xlsx, sheet yang dipilih benar, dan kolom NIP/Nama ada di 20 baris teratas.",
		)

	if any(k in hay for k in ("mandatoryerror", "duplicateentryerror", "validationerror", "linkvalidationerror", "timestampmismatcherror")) or status == 417:
		return (
			"Proses ditolak karena data belum sesuai aturan",
			with_reason("Ada kolom wajib yang kosong, data duplikat, atau melanggar aturan validasi sistem."),
			"Baca pesan sistem di atas, lengkapi atau perbaiki isian formulir, lalu simpan ulang.",
		)

	if low_act in ("client.vue_error", "client.window_error", "client.unhandled_rejection", "client.http_non_json_error") or status >= 500 or "serverexception" in hay:
		return (
			"Terjadi kendala teknis pada aplikasi / server",
			with_reason(HTTP_PLAIN_MESSAGES.get(status, "Aplikasi atau server mengalami error tak terduga saat memproses permintaan.")),
			"Minta pengguna muat ulang aplikasi. Jika kejadian berulang, klik 'Copy Ringkasan Diagnostik' lalu kirim ke tim IT.",
		)

	level = str(event.get("level") or "Error")
	fallback_msg = HTTP_PLAIN_MESSAGES.get(status) or ("Tindakan dibatasi atau ditolak oleh sistem." if level == "Warning" else "Proses tidak dapat diselesaikan.")
	title = "Tindakan ditolak / perlu perhatian" if level == "Warning" else "Proses gagal diselesaikan"
	hint = "Cek detail pesan di atas. Jika penyebab belum jelas, salin ringkasan diagnostik dan kirim ke tim IT."
	return title, with_reason(fallback_msg), hint


def explain_activity(event: dict) -> dict:
	"""Build plain-Indonesian context so non-technical HR users understand what happened, when, and while doing what."""
	ev = event or {}
	level = str(ev.get("level") or "Info")
	category = str(ev.get("category") or "System")
	source = str(ev.get("source") or "Desk")
	when_at = _format_plain_time(ev.get("event_time"))
	when_doing = _describe_when_doing(ev)
	is_issue = level in ("Error", "Warning") or bool(ev.get("error_type") or ev.get("error_message"))

	if is_issue:
		what, problem, hint = _diagnose_issue(ev, when_doing)
	else:
		activity_phrase = when_doing[5:] if when_doing.startswith("Saat ") else when_doing
		what = f"Berhasil {activity_phrase}"
		problem = ""
		hint = ""

	return {
		"what": what,
		"when_at": when_at,
		"when_doing": when_doing,
		"problem": problem,
		"hint": hint,
		"level_label": LEVEL_LABELS.get(level, level),
		"category_label": CATEGORY_LABELS.get(category, category),
		"source_label": SOURCE_LABELS.get(source, source),
	}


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


def _resolve_failed_login_user(form_dict: dict | None) -> str | None:
	raw_usr = str((form_dict or {}).get("usr") or "").strip()
	if not raw_usr or raw_usr == "Guest":
		return None
	if frappe.db.exists("User", raw_usr):
		return raw_usr
	by_username = frappe.db.get_value("User", {"username": raw_usr}, "name")
	return by_username or None


def _persist_activity_entry(entry: dict) -> None:
	try:
		if not getattr(frappe.local, "db", None):
			return
		doc = frappe.get_doc({"doctype": "HRM User Activity Log", **entry})
		doc.flags.ignore_permissions = True
		doc.flags.ignore_links = True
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
	doc.flags.ignore_links = True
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
		if action in ISSUE_ONLY_ACTIONS and level == "Info" and status_code < 400:
			return
		source = detect_source(
			path=path,
			referer=referer,
			user_agent=headers.get("User-Agent", ""),
			explicit_source=headers.get("X-Custom-HR-Source"),
		)
		started = getattr(frappe.local, "_hrm_activity_start", None)
		duration_ms = int((time.perf_counter() - started) * 1000) if started else 0
		db_user = user if user != "Guest" else (
			_resolve_failed_login_user(form_dict) if "login" in action.lower() else None
		)
		emp_id, emp_name = _resolve_employee_for_user(db_user or "")

		client_ctx = {}
		client_sid = (headers.get("X-Client-Session-Id") or "").strip()
		client_route = (headers.get("X-Custom-HR-Route") or "").strip()
		if client_sid:
			client_ctx["client_session_id"] = client_sid[:80]
		if client_route:
			client_ctx["route"] = client_route[:200]

		entry = {
			"event_time": now_datetime().replace(microsecond=0),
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
			"request_id": str(form_dict.get("request_id") or headers.get("X-Client-Request-Id") or "")[:140],
			"ip_address": (getattr(frappe.local, "request_ip", None) or headers.get("X-Forwarded-For", "").split(",")[0].strip())[:140],
			"user_agent": (headers.get("User-Agent", "") or "")[:500],
			"summary": build_summary(action, http_method, status_code, ref_dt, ref_name, resp_info),
			"error_type": resp_info["error_type"],
			"error_message": resp_info["error_message"],
			"request_payload": safe_json_dumps(form_dict),
			"response_summary": safe_json_dumps(resp_info["summary_data"]),
			"client_metadata": safe_json_dumps(client_ctx) if client_ctx else "",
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
