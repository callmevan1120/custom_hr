"""One-time patch: check Allow Self Approval on every transition of HR workflows.

Overtime Request workflow is no longer managed by fixtures, so Desk edits persist
across migrations after this patch runs once.
"""

import frappe

from custom_hr.patches import setup_overtime_workflow
from custom_hr.patches.setup_native_leave_workflow import NAME as LEAVE_WORKFLOW

HR_WORKFLOWS = (setup_overtime_workflow.NAME, LEAVE_WORKFLOW)


def enable_self_approval(workflow_name: str) -> bool:
	if not frappe.db.exists("Workflow", workflow_name):
		return False
	wf = frappe.get_doc("Workflow", workflow_name)
	changed = False
	for row in wf.transitions or []:
		if not row.allow_self_approval:
			row.allow_self_approval = 1
			changed = True
	if changed:
		wf.save(ignore_permissions=True)
	return changed


def execute():
	setup_overtime_workflow.execute()
	changed = False
	for name in HR_WORKFLOWS:
		changed = enable_self_approval(name) or changed
	if changed:
		frappe.clear_cache(doctype="Workflow")
