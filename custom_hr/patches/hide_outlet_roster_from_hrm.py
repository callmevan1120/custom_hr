"""Hide unused Roster Outlet navigation entries from the HRM Workspace and Sidebar."""

import json

import frappe


def hide_from_sidebar(doc) -> bool:
	before = len(doc.items)
	doc.items = [
		row for row in doc.items
		if not (row.link_to == "outlet-roster" or (row.label or "").strip() == "Roster Outlet")
	]
	if len(doc.items) == before:
		return False
	for idx, item in enumerate(doc.items, 1):
		item.idx = idx
	return True


def hide_from_workspace(doc) -> bool:
	changed = False
	before = len(doc.shortcuts)
	doc.shortcuts = [
		row for row in doc.shortcuts
		if not (row.link_to == "outlet-roster" or (row.label or "").strip() == "Roster Outlet")
	]
	if len(doc.shortcuts) != before:
		changed = True
		for idx, item in enumerate(doc.shortcuts, 1):
			item.idx = idx
	if doc.content:
		try:
			blocks = json.loads(doc.content)
			if isinstance(blocks, list):
				filtered = [
					b for b in blocks
					if not (
						isinstance(b, dict)
						and b.get("type") == "shortcut"
						and (b.get("data") or {}).get("shortcut_name") == "Roster Outlet"
					)
				]
				if len(filtered) != len(blocks):
					doc.content = json.dumps(filtered, separators=(",", ":"))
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
			if hide_from_sidebar(sb):
				sb.flags.ignore_links = True
				sb.save(ignore_permissions=True)
		elif frappe.db.exists("Workspace Sidebar", "HRM"):
			sb = frappe.get_doc("Workspace Sidebar", "HRM")
			if hide_from_sidebar(sb):
				sb.flags.ignore_links = True
				sb.save(ignore_permissions=True)
		if frappe.db.exists("Workspace", "HRM"):
			ws = frappe.get_doc("Workspace", "HRM")
			if hide_from_workspace(ws):
				ws.flags.ignore_links = True
				ws.save(ignore_permissions=True)
	finally:
		frappe.flags.in_import = previous_in_import
		frappe.conf.developer_mode = previous_developer_mode
	frappe.clear_cache()
