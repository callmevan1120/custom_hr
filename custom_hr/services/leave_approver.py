"""Leave Approver for outlet employees comes from the Outlet (Approver 1)."""

import frappe
from frappe.model.workflow import apply_workflow, get_transitions
from hrms.api import (
	get_department_approvers as hrms_get_department_approvers,
	get_expense_approval_details as hrms_get_expense_approval_details,
	get_leave_approval_details as hrms_get_leave_approval_details,
)
from hrms.hr.doctype.leave_application.leave_application import get_employee_leave_approver

from custom_hr.services.department_approvers import stage_approvers

PENDING_PL = "Menunggu PL"
PENDING_STAGES = (PENDING_PL, "Menunggu SPV", "Menunggu Approver 1", "Menunggu Approver 2")  # stages that wait for one named approver
DEPARTMENT_STAGES = ("Menunggu Approver 1", "Menunggu Approver 2")  # waiting for row 1 / row 2
SUBMIT_ACTIONS = ("Ajukan ke PL", "Ajukan ke SPV", "Ajukan ke Approver 1", "Ajukan ke Approver 2", "Ajukan ke HRD")


@frappe.whitelist()
def get_leave_approver(employee, leave_application=None):
	"""HRMS lookup (Employee, then Department), falling back to the Outlet's Approver 1."""
	approver = get_employee_leave_approver(employee)
	if approver:
		return approver
	outlet = frappe.db.get_value("Employee", employee, "outlet")
	return outlet and (frappe.db.get_value("Outlet", outlet, "approver_1") or frappe.db.get_value("Outlet", outlet, "approver_2"))


def _approval_details_without_dept_perm(employee: str, field: str, parentfield: str, mandatory_setting: str) -> dict:
	"""Resolve an employee's own approval details after verifying Employee read access (no Department read required)."""
	frappe.has_permission("Employee", "read", employee, throw=True)
	approver, department = frappe.get_cached_value("Employee", employee, [field, "department"]) or (None, None)
	if not approver and department:
		approver = frappe.db.get_value(
			"Department Approver",
			{"parent": department, "parentfield": parentfield, "idx": 1},
			"approver",
		)
	approver_name = frappe.db.get_value("User", approver, "full_name", cache=True) if approver else None
	department_approvers = hrms_get_department_approvers(department, parentfield)
	if approver and approver not in [a.name for a in department_approvers]:
		department_approvers.append({"name": approver, "full_name": approver_name})
	return {
		field: approver,
		f"{field}_name": approver_name,
		"department_approvers": department_approvers,
		"is_mandatory": frappe.db.get_single_value("HR Settings", mandatory_setting),
	}


@frappe.whitelist()
def get_leave_approval_details(employee):
	"""Same answer for the HRMS mobile app: the Outlet approver is the default and a listed option."""
	try:
		details = hrms_get_leave_approval_details(employee)
	except frappe.PermissionError:
		frappe.clear_messages()
		details = _approval_details_without_dept_perm(
			employee, "leave_approver", "leave_approvers", "leave_approver_mandatory_in_leave_application"
		)
	if details.get("leave_approver"):
		return details
	approver = get_leave_approver(employee)
	if approver:
		name = frappe.db.get_value("User", approver, "full_name")
		details.update(leave_approver=approver, leave_approver_name=name)
		details["department_approvers"] = [*details["department_approvers"], {"name": approver, "full_name": name}]
	return details


@frappe.whitelist()
def get_expense_approval_details(employee):
	"""Resolve expense approvers for the HRMS mobile app without requiring Department read permission."""
	try:
		return hrms_get_expense_approval_details(employee)
	except frappe.PermissionError:
		frappe.clear_messages()
		return _approval_details_without_dept_perm(
			employee, "expense_approver", "expense_approvers", "expense_approver_mandatory_in_expense_claim"
		)


def fill_leave_approver(doc, method=None):
	"""before_validate: a Leave Application created without an approver (HR, API) still gets one."""
	if doc.employee and not doc.leave_approver:
		doc.leave_approver = get_leave_approver(doc.employee)


def submit_to_approver(doc, method=None):
	"""after_insert: take the 'Ajukan' step for the employee. Leaves without one (non-outlet) stay Open."""
	if getattr(getattr(doc, "flags", None), "defer_submit_until_attachment", False):
		return
	for transition in get_transitions(doc):
		if transition.action in SUBMIT_ACTIONS:
			try:
				apply_workflow(doc, transition.action)
			except (frappe.ValidationError, frappe.PermissionError):
				frappe.clear_messages()  # stays Open; the employee can still press the button
			return


def hand_over_to_approver_2(doc, method=None):
	"""on_update: at Menunggu SPV the outlet's Approver 2 becomes the leave approver; at Menunggu Approver 1 / 2 the Department's row 1 / 2
	(stage 1 is the Employee's own Leave Approver when the Department has no table).

	Set after the save instead of through the workflow state: native on_update would then
	un-share the request from the PL, which the PL has no permission to do. The PL keeps read access.
	"""
	state = doc.get("leave_workflow_state")
	if state == "Menunggu SPV":
		outlet = frappe.db.get_value("Employee", doc.employee, "outlet")
		spv = outlet and frappe.db.get_value("Outlet", outlet, "approver_2")
	elif state in DEPARTMENT_STAGES:
		rows = stage_approvers(doc.employee)
		row = DEPARTMENT_STAGES.index(state)
		spv = rows[row] if len(rows) > row else None
	else:
		return
	if not spv or doc.leave_approver == spv:
		return
	doc.db_set({"leave_approver": spv, "leave_approver_name": frappe.utils.get_fullname(spv)})
	frappe.share.add_docshare(doc.doctype, doc.name, spv, submit=1, flags={"ignore_share_permission": True})


def stage_label(state, doc):
	"""Name the approver instead of the generic 'Menunggu PL' / 'Menunggu SPV' state."""
	name = doc.get("leave_approver_name") or doc.get("leave_approver")
	return f"Waiting for {name}" if state in PENDING_STAGES and name else state
