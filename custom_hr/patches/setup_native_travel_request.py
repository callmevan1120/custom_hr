# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Switch HRM sidebar navigation and Rekap report ref_doctype from Perjalanan Dinas to Travel Request."""

import frappe

from custom_hr.patches.optimize_hrm_sidebar import execute as sync_hrm_sidebar


def execute():
	sync_hrm_sidebar()
	if (
		frappe.db.exists("Report", "Rekap Perjalanan Dinas")
		and frappe.db.get_value("Report", "Rekap Perjalanan Dinas", "ref_doctype") != "Travel Request"
	):
		frappe.db.set_value("Report", "Rekap Perjalanan Dinas", "ref_doctype", "Travel Request", update_modified=False)
