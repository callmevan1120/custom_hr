"""Employee.outlet defaults to the Outlet of the Employee's Company."""

import frappe


def fill_outlet(doc, method=None):
	"""Employee validate: Outlets are named after their Company, so only fill when that Outlet exists."""
	if doc.company and not doc.outlet and frappe.db.exists("Outlet", doc.company):
		doc.outlet = doc.company


@frappe.whitelist()
def get_current_employee_info() -> dict:
	"""hrms.api.get_current_employee_info plus the Outlet and server-side BPJS menu window flag."""
	from hrms.api import get_current_employee_info as hrms_get_current_employee_info
	from custom_hr.services.bpjs_proof_ocr import is_bpjs_upload_window_open

	info = hrms_get_current_employee_info()
	if info:
		outlet = frappe.db.get_value("Employee", info["name"], "outlet")
		info["outlet"] = outlet
		info["bpjs_proof_open"] = bool(outlet and is_bpjs_upload_window_open())
	return info
