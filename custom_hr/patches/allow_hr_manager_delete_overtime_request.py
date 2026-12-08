"""Allow HR Manager to delete Overtime Request records (including Custom DocPerm on existing sites)."""

import frappe
from frappe.permissions import update_permission_property


def execute():
	if not frappe.db.exists("DocType", "Overtime Request"):
		return
	if frappe.db.exists("Custom DocPerm", {"parent": "Overtime Request", "role": "HR Manager", "permlevel": 0}):
		update_permission_property("Overtime Request", "HR Manager", 0, "delete", 1, validate=False)
	frappe.clear_cache(doctype="Overtime Request")
