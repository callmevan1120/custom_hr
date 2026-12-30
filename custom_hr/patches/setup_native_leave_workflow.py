"""One-time native Workflow configuration. No custom approval runtime/hooks.

Once installed, administrators edit the Workflow document in Desk. This setup
does not overwrite it on subsequent migrations.
"""

import frappe

from custom_hr.services.approval_override import department_leave_transitions, leave_transitions

NAME = "Approval Cuti dan Izin"
STATE_FIELD = "leave_workflow_state"
OUTLET = 'frappe.db.get_value("Employee", doc.employee, "outlet")'
PL = f'frappe.db.get_value("Outlet", {OUTLET}, "approver_1")'
SPV = f'frappe.db.get_value("Outlet", {OUTLET}, "approver_2")'
EMPLOYEE_USER = 'frappe.db.get_value("Employee", doc.employee, "user_id")'
# Approver 2 is optional: its stage runs only when set, not the employee and not the PL again.
NEEDS_SPV = f'{SPV} and {SPV} != {PL} and {EMPLOYEE_USER} != {SPV}'
SKIP_SPV = f'not ({NEEDS_SPV})'
# Non-outlet employees: rows 1 and 2 of their Department's Leave & Overtime Approvers are the two optional stages.
DEPARTMENT = 'frappe.db.get_value("Employee", doc.employee, "department")'
APPROVER_1, APPROVER_2 = (
	f'frappe.db.get_value("Department Approver", {{"parent": {DEPARTMENT}, "parentfield": "leave_approvers", "idx": {idx}}}, "approver")'
	for idx in (1, 2)
)
NON_OUTLET = f'not {OUTLET}'
# Every non-outlet leave ends at HRD. Without a department table the Employee's Leave Approver is stage 1.
EMPLOYEE_APPROVER = 'frappe.db.get_value("Employee", doc.employee, "leave_approver")'
STAGE_1 = f'({APPROVER_1} or {EMPLOYEE_APPROVER})'
NEEDS_APPROVER_2 = f'{APPROVER_2} and {APPROVER_2} != {STAGE_1} and {EMPLOYEE_USER} != {APPROVER_2}'
SKIP_APPROVER_2 = f'not ({NEEDS_APPROVER_2})'
PENDING_APPROVER_1, PENDING_APPROVER_2 = "Menunggu Approver 1", "Menunggu Approver 2"


def configuration():
	outlet, pl, spv = OUTLET, PL, SPV
	not_self = 'doc.owner != frappe.session.user and frappe.db.get_value("Employee", doc.employee, "user_id") != frappe.session.user'
	states = []
	for name, status, role, update_field, update_value in [
		("Open", "0", "All", "status", "Open"),
		("Menunggu PL", "0", "PL Outlet", "leave_approver", pl),
		# Approver 2 becomes the leave approver in leave_approver.hand_over_to_approver_2, not here.
		("Menunggu SPV", "0", "SPV Outlet", "status", "Open"),
		# Rows 1 and 2 become the leave approver in leave_approver.hand_over_to_approver_2, as for the SPV:
		# the row lookup does not fit the 140-character Update Value.
		(PENDING_APPROVER_1, "0", "Leave Approver", "status", "Open"),
		(PENDING_APPROVER_2, "0", "Leave Approver", "status", "Open"),
		("Menunggu HRD", "0", "HR Manager", "status", "Open"),
		("Approved", "1", "HR Manager", "status", "Approved"),
		("Rejected", "1", "HR Manager", "status", "Rejected"),
		("Cancelled", "2", "HR Manager", "status", "Cancelled"),
		("Approved (Draft Lama)", "0", "HR Manager", "status", "Approved"),
		("Rejected (Draft Lama)", "0", "HR Manager", "status", "Rejected"),
	]:
		states.append(dict(state=name, doc_status=status, allow_edit=role,
			update_field=update_field, update_value=update_value,
			evaluate_as_expression=int(name == "Menunggu PL"), send_email=0))
	transitions = []
	def transition(state, action, target, role, condition, self_approval=1):
		transitions.append(dict(state=state, action=action, next_state=target,
			allowed=role, condition=condition, allow_self_approval=self_approval))
	employee_user = EMPLOYEE_USER
	transition("Open", "Ajukan ke PL", "Menunggu PL", "All",
		f'{outlet} and {pl} and doc.owner == frappe.session.user and {employee_user} != {pl}', 1)
	no_pl = f'{outlet} and doc.owner == frappe.session.user and (not {pl} or {employee_user} == {pl})'
	# No PL to ask (outlet without one, or the PL's own leave): Approver 2 if set, else straight to HRD.
	transition("Open", "Ajukan ke SPV", "Menunggu SPV", "All", f'{no_pl} and {NEEDS_SPV}', 1)
	transition("Open", "Ajukan ke HRD", "Menunggu HRD", "All", f'{no_pl} and {SKIP_SPV}', 1)
	pl_condition = f'{outlet} and doc.leave_approver == frappe.session.user and {pl} == frappe.session.user'
	transition("Menunggu PL", "Approve", "Menunggu SPV", "PL Outlet", f'{pl_condition} and {not_self} and {NEEDS_SPV}')
	transition("Menunggu PL", "Approve", "Menunggu HRD", "PL Outlet", f'{pl_condition} and {not_self} and {SKIP_SPV}')
	transition("Menunggu PL", "Reject", "Rejected", "PL Outlet", pl_condition, 1)
	spv_condition = f'{outlet} and doc.leave_approver == frappe.session.user and {spv} == frappe.session.user'
	transition("Menunggu SPV", "Approve", "Menunggu HRD", "SPV Outlet", f'{spv_condition} and {not_self}')
	transition("Menunggu SPV", "Reject", "Rejected", "SPV Outlet", spv_condition, 1)
	transitions.extend(leave_transitions())  # a user holding every approver role may step in when PL is stuck
	# The SPV (row 2) outranks the Leader (row 1): the SPV's own leave goes straight to HRD, never to the Leader.
	own_approver_2 = f'({APPROVER_2} and {employee_user} == {APPROVER_2})'
	submitted = f'{NON_OUTLET} and doc.owner == frappe.session.user'
	transition("Open", "Ajukan ke Approver 1", PENDING_APPROVER_1, "All",
		f'{submitted} and {STAGE_1} and {employee_user} != {STAGE_1} and not {own_approver_2}', 1)
	own_approver_1 = f'{submitted} and {STAGE_1} and {employee_user} == {STAGE_1}'
	transition("Open", "Ajukan ke Approver 2", PENDING_APPROVER_2, "All", f'{own_approver_1} and {NEEDS_APPROVER_2}', 1)
	# no stage 1 at all, or the requester is stage 1 / the SPV: straight to HRD
	transition("Open", "Ajukan ke HRD", "Menunggu HRD", "All",
		f'{submitted} and (not {STAGE_1} or {employee_user} == {STAGE_1} or {own_approver_2}) and {SKIP_APPROVER_2}', 1)
	approver_1 = f'{NON_OUTLET} and doc.leave_approver == frappe.session.user and {STAGE_1} == frappe.session.user'
	transition(PENDING_APPROVER_1, "Approve", PENDING_APPROVER_2, "Leave Approver", f'{approver_1} and {not_self} and {NEEDS_APPROVER_2}')
	transition(PENDING_APPROVER_1, "Approve", "Menunggu HRD", "Leave Approver", f'{approver_1} and {not_self} and {SKIP_APPROVER_2}')
	transition(PENDING_APPROVER_1, "Reject", "Rejected", "Leave Approver", approver_1, 1)
	approver_2 = f'{NON_OUTLET} and doc.leave_approver == frappe.session.user and {APPROVER_2} == frappe.session.user'
	transition(PENDING_APPROVER_2, "Approve", "Menunggu HRD", "Leave Approver", f'{approver_2} and {not_self}')
	transition(PENDING_APPROVER_2, "Reject", "Rejected", "Leave Approver", approver_2, 1)
	transitions.extend(department_leave_transitions())
	# HR may approve a request it created for someone else, never its own leave.
	transition("Menunggu HRD", "Approve", "Approved", "HR Manager", f'{outlet} and {employee_user} != frappe.session.user', 1)
	transition("Menunggu HRD", "Reject", "Rejected", "HR Manager", outlet, 1)
	# Every non-outlet leave at HRD came through the department stages; HR decides it even if the table changed since.
	transition("Menunggu HRD", "Approve", "Approved", "HR Manager", f'not {outlet} and {employee_user} != frappe.session.user', 1)
	transition("Menunggu HRD", "Reject", "Rejected", "HR Manager", f'not {outlet}', 1)
	# No leave is approved from Open any more (every one reaches HRD); HR may still reject a draft left Open.
	for role in ["HR Manager", "System Manager"]:
		transition("Open", "Reject", "Rejected", role, NON_OUTLET, 1)
	for role in ["HR Manager", "System Manager"]:
		for state in ["Approved", "Rejected"]:
			transition(state, "Cancel", "Cancelled", role, "", 1)
	return dict(doctype="Workflow", workflow_name=NAME, document_type="Leave Application",
		is_active=1, workflow_state_field=STATE_FIELD, send_email_alert=0,
		states=states, transitions=transitions)


def grant_status_edit():
	"""Only higher-level status editing goes to the outlet approver roles; requests are shared individually."""
	for role in ("PL Outlet", "SPV Outlet"):
		if not frappe.db.exists("Role", role):
			frappe.get_doc(dict(doctype="Role", role_name=role, desk_access=1)).insert()
		if not frappe.db.exists("Custom DocPerm", {"parent": "Leave Application", "role": role, "permlevel": 1}):
			frappe.get_doc(dict(doctype="Custom DocPerm", parent="Leave Application",
				role=role, permlevel=1, read=1, write=1)).insert()


def execute():
	if frappe.db.exists("Workflow", NAME):
		return  # Never replace administrator edits.
	active = frappe.db.get_value("Workflow", {"document_type": "Leave Application", "is_active": 1}, "name")
	if active:
		frappe.throw("Review the existing Leave Application workflow first: " + active)
	if not frappe.db.exists("Role", "PL Outlet"):
		frappe.get_doc(dict(doctype="Role", role_name="PL Outlet", desk_access=1)).insert()
	config = configuration()
	for state in config["states"]:
		if not frappe.db.exists("Workflow State", state["state"]):
			frappe.get_doc(dict(doctype="Workflow State", workflow_state_name=state["state"])).insert()
	for action in {t["action"] for t in config["transitions"]}:
		if not frappe.db.exists("Workflow Action Master", action):
			frappe.get_doc(dict(doctype="Workflow Action Master", workflow_action_name=action)).insert()
	frappe.get_doc(config).insert()
	# Only higher-level status editing is granted to PL. Read/write/submit of
	# individual requests comes from native share_doc_with_approver, not broad HR access.
	from frappe.permissions import setup_custom_perms
	setup_custom_perms("Leave Application")
	grant_status_edit()
	frappe.clear_cache(doctype="Leave Application")
	# Workflow.on_update populates blanks by docstatus. Correct historical state
	# labels without changing status, docstatus, modified or historical effects.
	previous_mute = frappe.flags.mute_emails
	frappe.flags.mute_emails = True
	try:
		for row in frappe.get_all("Leave Application", fields=["name", "docstatus", "status", "employee", "leave_approver"]):
			state = row.status if row.status in {"Approved", "Rejected", "Cancelled"} else "Open"
			if row.docstatus == 0 and row.status in {"Approved", "Rejected"}:
				state += " (Draft Lama)"
			values = {STATE_FIELD: state}
			if row.docstatus == 0 and row.status == "Open":
				outlet = frappe.db.get_value("Employee", row.employee, "outlet")
				if outlet:
					pl = frappe.db.get_value("Outlet", outlet, "approver_1")
					if not pl or "PL Outlet" not in frappe.get_roles(pl):
						frappe.throw("Configure an Approver 1 with PL Outlet role for " + outlet)
					values.update({STATE_FIELD: "Menunggu PL", "leave_approver": pl,
						"leave_approver_name": frappe.utils.get_fullname(pl)})
			frappe.db.set_value("Leave Application", row.name, values, update_modified=False)
			if values[STATE_FIELD] == "Menunggu PL":
				from hrms.hr.utils import share_doc_with_approver
				share_doc_with_approver(frappe.get_doc("Leave Application", row.name), values["leave_approver"])
	finally:
		frappe.flags.mute_emails = previous_mute
	frappe.clear_cache(doctype="Leave Application")
