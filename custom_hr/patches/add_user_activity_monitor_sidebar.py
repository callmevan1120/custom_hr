"""Add User Activity Monitor and HRM User Activity Log links to HRM Sidebar and Workspace."""

import json

import frappe

SIDEBAR_ENTRIES = (
	("User Activity Monitor", "Page", "user-activity-monitor"),
	("HRM User Activity Log", "DocType", "HRM User Activity Log"),
)


def add_to_sidebar(doc) -> bool:
	changed = False
	for label, link_type, link_to in SIDEBAR_ENTRIES:
		if any(row.link_to == link_to and row.link_type == link_type for row in doc.items):
			continue
		doc.append(
			"items",
			{
				"type": "Link",
				"label": label,
				"link_type": link_type,
				"link_to": link_to,
				"child": 1,
				"collapsible": 1,
				"hidden": 0,
				"open_in_new_tab": 1,
			},
		)
		changed = True
	if changed:
		for idx, item in enumerate(doc.items, 1):
			item.idx = idx
	return changed


def add_to_workspace(doc) -> bool:
	changed = False
	if not any(row.link_to == "user-activity-monitor" and row.type == "Page" for row in doc.shortcuts):
		doc.append(
			"shortcuts",
			{
				"color": "Blue",
				"doc_view": "",
				"label": "User Activity Monitor",
				"link_to": "user-activity-monitor",
				"type": "Page",
			},
		)
		for idx, item in enumerate(doc.shortcuts, 1):
			item.idx = idx
		changed = True

	if doc.content:
		try:
			blocks = json.loads(doc.content)
			if isinstance(blocks, list) and not any(
				isinstance(b, dict)
				and b.get("type") == "shortcut"
				and (b.get("data") or {}).get("shortcut_name") == "User Activity Monitor"
				for b in blocks
			):
				new_block = {
					"id": "scUam",
					"type": "shortcut",
					"data": {"shortcut_name": "User Activity Monitor", "col": 4},
				}
				insert_at = next(
					(
						idx
						for idx, b in enumerate(blocks)
						if isinstance(b, dict) and b.get("type") == "card"
					),
					len(blocks),
				)
				blocks.insert(insert_at, new_block)
				doc.content = json.dumps(blocks, separators=(",", ":"))
				changed = True
		except Exception:
			pass

	return changed


def execute():
	previous_developer_mode = frappe.conf.developer_mode
	previous_in_import = frappe.flags.in_import
	try:
		frappe.conf.developer_mode = 0
		frappe.flags.in_import = True
		if frappe.db.exists("DocType", "Sidebar") and frappe.db.exists("Sidebar", "HRM"):
			sb = frappe.get_doc("Sidebar", "HRM")
			if add_to_sidebar(sb):
				sb.flags.ignore_links = True
				sb.save(ignore_permissions=True)
		elif frappe.db.exists("Workspace Sidebar", "HRM"):
			sb = frappe.get_doc("Workspace Sidebar", "HRM")
			if add_to_sidebar(sb):
				sb.flags.ignore_links = True
				sb.save(ignore_permissions=True)
		if frappe.db.exists("Workspace", "HRM"):
			ws = frappe.get_doc("Workspace", "HRM")
			if add_to_workspace(ws):
				ws.flags.ignore_links = True
				ws.save(ignore_permissions=True)
	finally:
		frappe.flags.in_import = previous_in_import
		frappe.conf.developer_mode = previous_developer_mode
	frappe.clear_cache()
