# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Biometric attendance ingestion for Hikvision / Fingerspot Vivo (ISAPI) terminals.

Supports both:
- Pull catch-up (`sync_hikvision_events`): HR-authenticated batch POST from a LAN sync script.
- Push realtime (`push`): Hikvision HttpHostNotification webhook authenticated via HR credentials
  or `frappe.conf.biometric_webhook_token`.
"""

from datetime import datetime, time, timedelta
import hmac
import json
import re

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, getdate

from custom_hr.services.outlet_shift import normalize_checkin_datetime

HR_ROLES = frozenset({"HR Manager", "HR User", "System Manager"})
VALID_HIKVISION_MAJOR = 5
# 1=Card pass, 38=Fingerprint pass, 75=Face verify pass.
# Excludes 104 (distant/anti-spoof camera noise), 76/39 (verify fail), 21/22 (door lock/unlock).
VALID_HIKVISION_MINORS = frozenset({1, 38, 75})
DEFAULT_DEBOUNCE_MINUTES = 10
MAX_BATCH_SIZE = 500
MAX_DEVICE_ID_LEN = 140

STATUS_MAP = {
	"checkin": "IN",
	"breakin": "IN",
	"overtimein": "IN",
	"checkout": "OUT",
	"breakout": "OUT",
	"overtimeout": "OUT",
}


def _is_hr_user() -> bool:
	user = frappe.session.user
	if not user or user == "Guest":
		return False
	return user == "Administrator" or bool(set(frappe.get_roles(user)) & HR_ROLES)


def _require_hr_user() -> None:
	if not _is_hr_user():
		frappe.throw(_("Hanya HR User / HR Manager / System Manager yang dapat menyinkronkan absen mesin."), frappe.PermissionError)


def _verify_webhook_auth(token: str | None = None) -> bool:
	"""Return True if already authenticated as HR, or False if authenticated via shared webhook token."""
	if _is_hr_user():
		return True
	configured = (frappe.conf.get("biometric_webhook_token") or "").strip()
	provided = (
		token
		or (frappe.request.headers.get("X-Biometric-Token") if getattr(frappe, "request", None) else None)
		or ""
	).strip()
	if not configured or not provided or not hmac.compare_digest(provided, configured):
		frappe.throw(_("Token webhook biometrik tidak valid."), frappe.AuthenticationError)
	return False


def normalize_mac(value: str | None) -> str:
	if not value:
		return ""
	cleaned = re.sub(r"[^0-9a-fA-F]", "", str(value)).lower()
	return cleaned if len(cleaned) == 12 else ""


def build_event_device_id(device_key: str | None, serial_no) -> str | None:
	key = (device_key or "").strip()
	serial = str(serial_no).strip() if serial_no not in (None, "") else ""
	if not key and not serial:
		return None
	mac = normalize_mac(key)
	prefix = f"hik:{mac}" if mac else (key if key.startswith("hik:") else f"hik:{key}" if key else "hik")
	tag = f"{prefix}#{serial}" if serial else prefix
	return tag[:MAX_DEVICE_ID_LEN]


def _int_or_none(value):
	if value in (None, "") or isinstance(value, bool):
		return None
	try:
		return int(value)
	except (TypeError, ValueError):
		return None


def parse_hikvision_event(raw, fallback_device_id: str | None = None) -> tuple[dict | None, str | None]:
	"""Normalize either an AcsEvent (pull) or HttpHostNotification AccessControllerEvent (push)."""
	if not isinstance(raw, dict):
		return None, "invalid_payload"

	# HttpHostNotification envelope wraps event fields inside AccessControllerEvent.
	if "AccessControllerEvent" in raw or "eventType" in raw:
		event_type = str(raw.get("eventType") or "").strip()
		if event_type and event_type != "AccessControllerEvent":
			return None, f"ignored_event_type:{event_type}"
		acs = raw.get("AccessControllerEvent")
		if not isinstance(acs, dict):
			return None, "missing_access_controller_event"
		major = _int_or_none(acs.get("majorEventType"))
		minor = _int_or_none(acs.get("subEventType"))
		raw_time = raw.get("dateTime") or acs.get("time")
		emp_id = str(acs.get("employeeNoString") or acs.get("employeeNo") or "").strip()
		serial_no = acs.get("serialNo")
		attendance_status = acs.get("attendanceStatus")
		device_key = raw.get("macAddress") or fallback_device_id or raw.get("ipAddress") or acs.get("deviceName")
	else:
		major = _int_or_none(raw.get("major"))
		minor = _int_or_none(raw.get("minor"))
		raw_time = raw.get("time") or raw.get("dateTime")
		emp_id = str(raw.get("employeeNoString") or raw.get("employeeNo") or "").strip()
		serial_no = raw.get("serialNo")
		attendance_status = raw.get("attendanceStatus")
		device_key = fallback_device_id or raw.get("macAddress") or raw.get("ipAddress") or raw.get("deviceName")

	if major != VALID_HIKVISION_MAJOR or minor not in VALID_HIKVISION_MINORS:
		return None, f"ignored_event:{major}:{minor}"
	if not emp_id:
		return None, "missing_employee_id"
	if not raw_time:
		return None, "missing_time"

	return {
		"major": major,
		"minor": minor,
		"time": raw_time,
		"employee_device_id": emp_id,
		"serial_no": serial_no,
		"attendance_status": str(attendance_status or "").strip(),
		"device_id": build_event_device_id(device_key, serial_no),
	}, None


def _try_parse_json(raw_text) -> dict | None:
	if isinstance(raw_text, bytes):
		raw_text = raw_text.decode("utf-8", errors="ignore")
	if not isinstance(raw_text, str):
		return None
	text = raw_text.strip()
	if not text.startswith("{"):
		return None
	try:
		parsed = json.loads(text)
	except (TypeError, ValueError):
		return None
	return parsed if isinstance(parsed, dict) else None


def extract_webhook_payload() -> dict | None:
	"""Read Hikvision HttpHostNotification JSON from multipart form/files or raw request body."""
	req = getattr(frappe, "request", None)
	if not req:
		return None

	for key in ("event_log", "AccessControllerEvent"):
		if key in req.form:
			parsed = _try_parse_json(req.form.get(key))
			if parsed is not None:
				return parsed
		if key in req.files:
			parsed = _try_parse_json(req.files[key].read())
			if parsed is not None:
				return parsed

	for value in req.form.values():
		parsed = _try_parse_json(value)
		if parsed is not None:
			return parsed
	for uploaded in req.files.values():
		if "json" in (uploaded.mimetype or "").lower() or (uploaded.filename or "").lower().endswith(".json"):
			parsed = _try_parse_json(uploaded.read())
			if parsed is not None:
				return parsed

	return _try_parse_json(req.get_data(as_text=True))


def resolve_employee(device_employee_id: str) -> dict | None:
	rows = frappe.get_all(
		"Employee",
		filters={"attendance_device_id": device_employee_id, "status": "Active"},
		fields=["name", "employee_name"],
		limit=2,
	)
	if not rows:
		return None
	if len(rows) > 1:
		frappe.throw(
			_("Attendance Device ID {0} dipakai lebih dari satu karyawan aktif.").format(device_employee_id),
			title=_("Duplikat Attendance Device ID"),
		)
	return rows[0]


def determine_log_type(
	employee: str,
	local_dt: datetime,
	*,
	explicit_status: str | None = None,
	debounce_minutes: int = DEFAULT_DEBOUNCE_MINUTES,
) -> tuple[str | None, str | None]:
	"""Decide IN/OUT for a biometric punch while rejecting exact duplicates and rapid double-scans."""
	# Lock the employee row so concurrent push + pull deliveries cannot race on IN/OUT or debounce.
	frappe.db.get_value("Employee", employee, "name", for_update=True)

	if frappe.db.exists("Employee Checkin", {"employee": employee, "time": local_dt}):
		return None, "duplicate_timestamp"

	debounce_seconds = max(0, cint(debounce_minutes)) * 60
	if debounce_seconds:
		window_start = local_dt - timedelta(seconds=debounce_seconds)
		window_end = local_dt + timedelta(seconds=debounce_seconds)
		nearby = frappe.db.exists(
			"Employee Checkin",
			{"employee": employee, "time": ["between", [window_start, window_end]]},
		)
		if nearby:
			return None, "debounced"

	mapped = STATUS_MAP.get(re.sub(r"[^a-zA-Z]", "", explicit_status or "").lower())
	if mapped:
		return mapped, None

	# First check an open shift IN whose actual window still covers local_dt (handles overnight shifts).
	latest_in = frappe.db.get_value(
		"Employee Checkin",
		{"employee": employee, "log_type": "IN", "time": ["<=", local_dt]},
		["name", "time", "shift_actual_end", "attendance"],
		order_by="time desc",
		as_dict=True,
	)
	if latest_in:
		in_time = get_datetime(latest_in.time)
		same_day = getdate(in_time) == getdate(local_dt)
		within_open_shift = bool(
			not latest_in.attendance
			and latest_in.shift_actual_end
			and local_dt <= get_datetime(latest_in.shift_actual_end)
		)
		if same_day or within_open_shift:
			return "OUT", None

	return "IN", None


def ingest_hikvision_event(
	raw_event,
	*,
	device_id: str | None = None,
	debounce_minutes: int = DEFAULT_DEBOUNCE_MINUTES,
) -> dict:
	parsed, ignore_reason = parse_hikvision_event(raw_event, fallback_device_id=device_id)
	if not parsed:
		return {"status": "ignored", "reason": ignore_reason}

	try:
		local_dt = normalize_checkin_datetime(parsed["time"])
	except (ValueError, TypeError, OverflowError, KeyError):
		return {"status": "skipped", "reason": "invalid_time", "raw_time": parsed["time"]}

	event_tag = parsed["device_id"]
	if event_tag and frappe.db.exists("Employee Checkin", {"device_id": event_tag}):
		return {"status": "skipped", "reason": "duplicate_event", "device_id": event_tag}

	emp = resolve_employee(parsed["employee_device_id"])
	if not emp:
		return {
			"status": "skipped",
			"reason": "employee_not_found",
			"employee_device_id": parsed["employee_device_id"],
			"device_id": event_tag,
		}

	log_type, skip_reason = determine_log_type(
		emp["name"],
		local_dt,
		explicit_status=parsed["attendance_status"],
		debounce_minutes=debounce_minutes,
	)
	if skip_reason:
		return {
			"status": "skipped",
			"reason": skip_reason,
			"employee": emp["name"],
			"time": str(local_dt),
			"device_id": event_tag,
		}

	doc = frappe.new_doc("Employee Checkin")
	doc.employee = emp["name"]
	doc.time = local_dt
	doc.log_type = log_type
	doc.device_id = event_tag
	doc.flags.from_biometric_device = True
	doc.insert()

	return {
		"status": "created",
		"checkin": doc.name,
		"employee": emp["name"],
		"log_type": log_type,
		"time": str(doc.time),
		"device_id": event_tag,
	}


def _event_sort_key(raw) -> tuple[str, int]:
	if not isinstance(raw, dict):
		return ("", 0)
	acs = raw.get("AccessControllerEvent") if isinstance(raw.get("AccessControllerEvent"), dict) else {}
	raw_time = str(raw.get("dateTime") or raw.get("time") or acs.get("time") or "")
	try:
		ts = normalize_checkin_datetime(raw_time).isoformat()
	except (ValueError, TypeError, OverflowError, KeyError):
		ts = raw_time
	serial = _int_or_none(acs.get("serialNo") if acs else raw.get("serialNo")) or 0
	return (ts, serial)


@frappe.whitelist(methods=["POST"])
def sync_hikvision_events(events=None, device_id: str | None = None, debounce_minutes: int = DEFAULT_DEBOUNCE_MINUTES) -> dict:
	"""Ingest a batch of Hikvision AcsEvent records in chronological order."""
	_require_hr_user()
	if isinstance(events, str):
		events = json.loads(events)
	if not isinstance(events, list):
		frappe.throw(_("Parameter 'events' harus berupa list JSON."))
	if len(events) > MAX_BATCH_SIZE:
		frappe.throw(_("Maksimal {0} event per permintaan sinkronisasi.").format(MAX_BATCH_SIZE))

	ordered = sorted(events, key=_event_sort_key)
	summary = {"created": 0, "skipped": 0, "ignored": 0, "errors": 0, "results": []}

	for idx, raw in enumerate(ordered):
		sp = f"biometric_ev_{idx}"
		frappe.db.savepoint(sp)
		try:
			res = ingest_hikvision_event(raw, device_id=device_id, debounce_minutes=debounce_minutes)
			status = res.get("status")
			if status in ("created", "skipped", "ignored"):
				summary[status] += 1
			summary["results"].append(res)
		except Exception as exc:
			frappe.db.rollback(save_point=sp)
			summary["errors"] += 1
			summary["results"].append({"status": "error", "error": str(exc)})

	return summary


@frappe.whitelist(allow_guest=True, methods=["POST"])
def push(token: str | None = None) -> dict:
	"""Receive realtime Hikvision HttpHostNotification push events."""
	already_hr = _verify_webhook_auth(token)
	payload = extract_webhook_payload()
	if not payload:
		return {"status": "ignored", "reason": "non_attendance_payload"}

	previous_user = frappe.session.user
	if not already_hr:
		frappe.set_user("Administrator")
	try:
		return ingest_hikvision_event(payload)
	finally:
		if not already_hr:
			frappe.set_user(previous_user)
