"""Add Perjalanan Dinas and Rekap Perjalanan Dinas links to the HRM sidebar."""

import frappe

from custom_hr.patches.add_hrm_sidebar_links import add_links

LINKS = [
	("Perjalanan Dinas", "DocType", "Perjalanan Dinas", "", "Attendance"),
	("Rekap Perjalanan Dinas", "Report", "Rekap Perjalanan Dinas", "", "Rekap Gaji per Departemen"),
]


def execute():
	if not frappe.db.exists("Workspace Sidebar", "HRM"):
		return
	previous_developer_mode = frappe.conf.developer_mode
	try:
		frappe.conf.developer_mode = 0
		doc = frappe.get_doc("Workspace Sidebar", "HRM")
		add_links(doc, LINKS)
		doc.flags.ignore_links = True
		doc.save(ignore_permissions=True)
	finally:
		frappe.conf.developer_mode = previous_developer_mode
