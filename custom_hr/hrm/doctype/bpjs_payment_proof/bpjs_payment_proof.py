# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

PERIOD_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class BPJSPaymentProof(Document):
	def validate(self):
		period = (self.period_month or "").strip()
		if not PERIOD_RE.match(period):
			frappe.throw(_("Periode Bulan harus menggunakan format YYYY-MM, misalnya 2026-12."))
		self.period_month = period

		if self.is_new():
			return

		if self.has_value_changed("review_status") and not self.flags.get("from_ocr_auto_review"):
			if self.review_status in ("Disetujui", "Ditolak"):
				self.reviewed_by = frappe.session.user
				self.reviewed_on = now_datetime()
				self.auto_approved = 0
			elif self.review_status == "Perlu Cek":
				self.reviewed_by = None
				self.reviewed_on = None
				self.auto_approved = 0
