# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

import hashlib

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime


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


def compute_integrity_hash(values: dict) -> str:
	canonical = "|".join(str(values.get(field) or "") for field in HASH_FIELDS)
	return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class HRMUserActivityLog(Document):
	def before_insert(self):
		if not self.event_time:
			self.event_time = now_datetime()
		self.integrity_hash = compute_integrity_hash(self.as_dict())

	def before_save(self):
		if not self.is_new():
			frappe.throw(_("HRM User Activity Log entries are immutable and cannot be modified."))

	def on_trash(self):
		if not getattr(self.flags, "allow_retention_cleanup", False):
			frappe.throw(_("HRM User Activity Log entries cannot be deleted manually."))
