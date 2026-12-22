"""Make Overtime Request submittable (Disetujui=1, Dibatalkan=2) and migrate existing approved rows."""

import frappe
from frappe.permissions import update_permission_property

CANCEL_ROLES = ("HR Manager", "System Manager")


def ensure_workflow_cancel_state() -> bool:
	"""Update Workflow 'Pengajuan Lembur' so Disetujui submits (1) and Batalkan cancels (2)."""
	if not frappe.db.exists("Workflow State", "Dibatalkan"):
		frappe.get_doc(
			{"doctype": "Workflow State", "workflow_state_name": "Dibatalkan", "style": "Danger"}
		).insert(ignore_permissions=True)
	if not frappe.db.exists("Workflow Action Master", "Batalkan"):
		frappe.get_doc(
			{"doctype": "Workflow Action Master", "workflow_action_name": "Batalkan"}
		).insert(ignore_permissions=True)

	if not frappe.db.exists("Workflow", "Pengajuan Lembur"):
		return False

	wf = frappe.get_doc("Workflow", "Pengajuan Lembur")
	changed = False

	has_cancelled = False
	for row in wf.states:
		if row.state == "Disetujui" and str(row.doc_status or "0") != "1":
			row.doc_status = "1"
			changed = True
		if row.state == "Dibatalkan":
			has_cancelled = True
			if str(row.doc_status or "0") != "2":
				row.doc_status = "2"
				changed = True

	if not has_cancelled:
		wf.append(
			"states",
			{
				"state": "Dibatalkan",
				"doc_status": "2",
				"allow_edit": "All",
				"send_email": 1,
			},
		)
		changed = True

	existing_transitions = {
		(t.state, t.action, t.next_state, t.allowed) for t in (wf.transitions or [])
	}
	for role in CANCEL_ROLES:
		key = ("Disetujui", "Batalkan", "Dibatalkan", role)
		if key not in existing_transitions:
			wf.append(
				"transitions",
				{
					"state": "Disetujui",
					"action": "Batalkan",
					"next_state": "Dibatalkan",
					"allowed": role,
					"allow_self_approval": 1,
					"condition": "",
				},
			)
			changed = True

	if changed:
		wf.save(ignore_permissions=True)
	return changed


def ensure_submittable_permissions() -> bool:
	"""Grant submit/cancel/amend on existing Custom DocPerm rows for HR Manager and System Manager."""
	if not frappe.db.exists("DocType", "Overtime Request"):
		return False
	changed = False
	for role in CANCEL_ROLES:
		row = frappe.db.get_value(
			"Custom DocPerm",
			{"parent": "Overtime Request", "role": role, "permlevel": 0},
			["name", "submit", "cancel", "amend"],
			as_dict=True,
		)
		if not row:
			continue
		for prop in ("submit", "cancel", "amend"):
			if not row.get(prop):
				update_permission_property("Overtime Request", role, 0, prop, 1, validate=False)
				changed = True
	return changed


def migrate_existing_approved_requests() -> int:
	"""Promote previously approved (status='Disetujui', docstatus=0) requests and child rows to docstatus=1."""
	if not frappe.db.table_exists("Overtime Request"):
		return 0

	names = frappe.get_all(
		"Overtime Request",
		filters={"status": "Disetujui", "docstatus": 0},
		pluck="name",
		ignore_permissions=True,
	)
	if names:
		frappe.db.sql(
			"UPDATE `tabOvertime Request` SET docstatus = 1 WHERE name IN %(names)s AND docstatus = 0",
			{"names": tuple(names)},
		)
		frappe.db.sql(
			"UPDATE `tabOvertime Request Employee` SET docstatus = 1 WHERE parent IN %(names)s AND docstatus = 0",
			{"names": tuple(names)},
		)

	# Keep child docstatus aligned with any already-submitted parent rows.
	frappe.db.sql(
		"""
		UPDATE `tabOvertime Request Employee` otre
		JOIN `tabOvertime Request` otr ON otr.name = otre.parent
		SET otre.docstatus = otr.docstatus
		WHERE otre.docstatus != otr.docstatus
		"""
	)
	return len(names)


def execute():
	previous_dev = frappe.conf.developer_mode
	try:
		frappe.conf.developer_mode = 0
		ensure_workflow_cancel_state()
		ensure_submittable_permissions()
		migrate_existing_approved_requests()
	finally:
		frappe.conf.developer_mode = previous_dev
	frappe.clear_cache(doctype="Overtime Request")
	frappe.clear_cache(doctype="Workflow")
