# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

import hashlib
import json
from datetime import datetime

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_datetime, now_datetime


HASH_FIELDS = (
	"event_time",
	"user",
	"source",
	"category",
	"level",
	"action",
	"http_status",
	"reference_doctype",
	"reference_name",
	"summary",
	"error_message",
	"request_payload",
)


def _canonical_value(field: str, value) -> str:
	if value is None or value == "":
		return ""
	if field == "event_time":
		if isinstance(value, datetime):
			return value.replace(microsecond=0).strftime("%Y-%m-%d %H:%M:%S")
		return str(value)[:19]
	if field == "http_status":
		try:
			iv = int(value)
			return str(iv) if iv else ""
		except (TypeError, ValueError):
			return str(value)
	return str(value)


def compute_integrity_hash(values: dict) -> str:
	canonical = "|".join(_canonical_value(field, values.get(field)) for field in HASH_FIELDS)
	return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_integrity_hash(values: dict) -> bool:
	recorded = (values.get("integrity_hash") or "").strip()
	if not recorded:
		return False
	return compute_integrity_hash(values) == recorded


def parse_device_from_ua(user_agent: str | None) -> str:
	"""Return a compact, human-readable platform + browser label from a User-Agent string."""
	ua = str(user_agent or "").strip()
	if not ua:
		return ""
	low = ua.lower()
	if "curl/" in low:
		return "curl / API"
	if "python-requests" in low or "httpx" in low or "urllib" in low:
		return "Python HTTP Client"

	platform = "Desktop"
	if any(tok in low for tok in ("iphone", "ipad", "ipod")):
		platform = "iOS"
	elif "android" in low:
		platform = "Android"
	elif "windows" in low:
		platform = "Windows"
	elif "mac os x" in low or "macintosh" in low:
		platform = "macOS"
	elif "linux" in low:
		platform = "Linux"

	browser = "Browser"
	if "capacitor" in low or "; wv)" in low or "customhr" in low:
		browser = "WebView"
	elif "edg/" in low or "edga/" in low or "edgios/" in low:
		browser = "Edge"
	elif "crios/" in low or ("chrome/" in low and "edg/" not in low):
		browser = "Chrome"
	elif "firefox/" in low or "fxios/" in low:
		browser = "Firefox"
	elif "safari/" in low:
		browser = "Safari"

	return f"{platform} {browser}"


def _parse_json_dict(raw) -> dict:
	if not raw:
		return {}
	if isinstance(raw, dict):
		return raw
	try:
		parsed = json.loads(raw)
		return parsed if isinstance(parsed, dict) else {}
	except Exception:
		return {}


def format_breadcrumbs_text(crumbs) -> str:
	if not isinstance(crumbs, list) or not crumbs:
		return ""
	lines = []
	for item in crumbs[:12]:
		if isinstance(item, dict):
			at = str(item.get("at") or "-")
			typ = str(item.get("type") or "event")
			detail = str(item.get("detail") or "")
			lines.append(f"[{at}] {typ}: {detail}".strip())
		elif item:
			lines.append(str(item))
	return "\n".join(lines)[:2000]


def enrich_diagnostic_fields(doc) -> None:
	"""Populate readable diagnostic fields from client_metadata, response_summary, and user_agent."""
	cmeta = _parse_json_dict(doc.get("client_metadata"))
	rsumm = _parse_json_dict(doc.get("response_summary"))

	if not doc.get("client_session_id") and cmeta.get("client_session_id"):
		doc.client_session_id = str(cmeta["client_session_id"])[:140]

	if not doc.get("client_route") and cmeta.get("route"):
		doc.client_route = str(cmeta["route"])[:140]

	if not doc.get("device_info"):
		parts = []
		dev = str(cmeta.get("device") or "").strip() or parse_device_from_ua(doc.get("user_agent"))
		if dev:
			parts.append(dev)
		if cmeta.get("viewport"):
			parts.append(str(cmeta["viewport"]))
		if cmeta.get("visibility"):
			vis = str(cmeta["visibility"])
			if cmeta.get("ms_since_visible") is not None:
				vis = f"{vis} ({cmeta['ms_since_visible']}ms)"
			parts.append(vis)
		if cmeta.get("online") is False:
			parts.append("offline")
		net = cmeta.get("network")
		if isinstance(net, dict) and net.get("effective_type"):
			parts.append(str(net["effective_type"]))
		if parts:
			doc.device_info = " | ".join(parts)[:140]

	if not doc.get("breadcrumbs") and cmeta.get("breadcrumbs"):
		doc.breadcrumbs = format_breadcrumbs_text(cmeta.get("breadcrumbs"))

	if not doc.get("response_preview"):
		preview_parts = []
		if cmeta.get("content_type"):
			preview_parts.append(f"content-type: {cmeta['content_type']}")
		if cmeta.get("redirected") and cmeta.get("final_url"):
			preview_parts.append(f"redirected -> {cmeta['final_url']}")
		if cmeta.get("body_preview"):
			preview_parts.append(str(cmeta["body_preview"]))
		elif rsumm.get("message") or rsumm.get("reason"):
			preview_parts.append(str(rsumm.get("message") or rsumm.get("reason")))
		if preview_parts:
			doc.response_preview = " | ".join(preview_parts)[:1000]


class HRMUserActivityLog(Document):
	def onload(self):
		from custom_hr.services.user_activity import explain_activity

		data = self.as_dict()
		data["detail"] = {
			"client_route": self.client_route or "",
			"request_payload": _parse_json_dict(self.request_payload),
			"client_metadata": _parse_json_dict(self.client_metadata),
		}
		self.set_onload("plain_explanation", explain_activity(data))

	def before_insert(self):
		dt = get_datetime(self.event_time) if self.event_time else now_datetime()
		self.event_time = dt.replace(microsecond=0)
		enrich_diagnostic_fields(self)
		self.integrity_hash = compute_integrity_hash(self.as_dict())

	def before_save(self):
		if not self.is_new():
			frappe.throw(_("HRM User Activity Log entries are immutable and cannot be modified."))

	def on_trash(self):
		if not getattr(self.flags, "allow_retention_cleanup", False):
			frappe.throw(_("HRM User Activity Log entries cannot be deleted manually."))


@frappe.whitelist()
def check_integrity(name: str) -> dict:
	doc = frappe.get_doc("HRM User Activity Log", name)
	if not frappe.has_permission("HRM User Activity Log", "read", doc):
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	verified = verify_integrity_hash(doc.as_dict())
	return {
		"name": doc.name,
		"integrity_hash": doc.integrity_hash or "",
		"verified": verified,
	}
