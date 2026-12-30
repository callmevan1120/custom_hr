"""One-time native Workflow setup for Overtime Request ('Pengajuan Lembur').

Once installed, administrators edit the Workflow document in Desk. This setup
never overwrites an existing Workflow on subsequent migrations.
"""

import frappe

from custom_hr.services.approval_override import overtime_transitions

NAME = "Pengajuan Lembur"


def configuration():
	states = [
		dict(state=state, doc_status=doc_status, allow_edit="All", send_email=1)
		for state, doc_status in (
			("Menunggu Leader", "0"),
			("Menunggu SPV", "0"),
			("Menunggu HRD", "0"),
			("Disetujui", "1"),
			("Ditolak", "0"),
			("Dibatalkan", "2"),
		)
	]

	def transition(state, action, target, role, condition):
		return dict(
			state=state,
			action=action,
			next_state=target,
			allowed=role,
			condition=condition,
			allow_self_approval=1,
			send_email_to_creator=0,
		)

	transitions = [
		transition("Menunggu Leader", "Setujui", "Menunggu SPV", "Outlet Leader", "doc.outlet and doc.approver_1 == frappe.session.user and doc.approver_2"),
		transition("Menunggu Leader", "Setujui", "Menunggu HRD", "Outlet Leader", "doc.outlet and doc.approver_1 == frappe.session.user and not doc.approver_2"),
		transition("Menunggu SPV", "Setujui", "Menunggu HRD", "SPV Outlet", "doc.outlet and doc.approver_2 == frappe.session.user"),
		transition("Menunggu HRD", "Setujui", "Disetujui", "HR Manager", ""),
		transition("Menunggu Leader", "Tolak", "Ditolak", "Outlet Leader", "doc.outlet and doc.approver_1 == frappe.session.user"),
		transition("Menunggu SPV", "Tolak", "Ditolak", "SPV Outlet", "doc.outlet and doc.approver_2 == frappe.session.user"),
		transition("Menunggu HRD", "Tolak", "Ditolak", "HR Manager", ""),
		*overtime_transitions(),
		transition("Menunggu Leader", "Setujui", "Menunggu SPV", "Overtime Approver", "not doc.outlet and doc.approver_1 == frappe.session.user and doc.approver_2"),
		transition("Menunggu Leader", "Setujui", "Menunggu HRD", "Overtime Approver", "not doc.outlet and doc.approver_1 == frappe.session.user and not doc.approver_2"),
		transition("Menunggu Leader", "Tolak", "Ditolak", "Overtime Approver", "not doc.outlet and doc.approver_1 == frappe.session.user"),
		transition("Menunggu SPV", "Setujui", "Menunggu HRD", "Overtime Approver", "not doc.outlet and doc.approver_2 == frappe.session.user"),
		transition("Menunggu SPV", "Tolak", "Ditolak", "Overtime Approver", "not doc.outlet and doc.approver_2 == frappe.session.user"),
		transition("Disetujui", "Batalkan", "Dibatalkan", "HR Manager", ""),
		transition("Disetujui", "Batalkan", "Dibatalkan", "System Manager", ""),
	]

	return dict(
		doctype="Workflow",
		workflow_name=NAME,
		document_type="Overtime Request",
		is_active=1,
		override_status=0,
		send_email_alert=0,
		enable_action_confirmation=0,
		workflow_state_field="status",
		states=states,
		transitions=transitions,
	)


def execute():
	if frappe.db.exists("Workflow", NAME):
		return  # Never replace administrator edits.
	config = configuration()
	for state in config["states"]:
		if not frappe.db.exists("Workflow State", state["state"]):
			frappe.get_doc(dict(doctype="Workflow State", workflow_state_name=state["state"])).insert(
				ignore_permissions=True
			)
	for action in {row["action"] for row in config["transitions"]}:
		if not frappe.db.exists("Workflow Action Master", action):
			frappe.get_doc(dict(doctype="Workflow Action Master", workflow_action_name=action)).insert(
				ignore_permissions=True
			)
	frappe.get_doc(config).insert(ignore_permissions=True)
	frappe.clear_cache(doctype="Workflow")
