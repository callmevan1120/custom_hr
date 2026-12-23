"""Detach HRM from the Frappe HR dock so it appears as its own standalone Desk app."""

import frappe

from custom_hr.patches.optimize_hrm_sidebar import ensure_hrm_dock


def execute():
	previous_developer_mode = frappe.conf.developer_mode
	previous_in_import = frappe.flags.in_import
	try:
		frappe.conf.developer_mode = 0
		frappe.flags.in_import = True
		ensure_hrm_dock()
	finally:
		frappe.conf.developer_mode = previous_developer_mode
		frappe.flags.in_import = previous_in_import
