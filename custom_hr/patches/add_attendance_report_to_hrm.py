"""Add Laporan Attendance report link to the HRM Sidebar and Workspace."""

import json

import frappe

REPORT_NAME = "Laporan Attendance"


def add_to_sidebar(doc) -> bool:
	if any(row.link_to == REPORT_NAME and row.link_type == "Report" for row in doc.items):
		return False

	new_row = {
		"type": "Link",
		"label": REPORT_NAME,
		"link_type": "Report",
		"link_to": REPORT_NAME,
		"child": 1,
		"collapsible": 1,
		"hidden": 0,
		"open_in_new_tab": 1,
	}

	insert_at = None
	for idx, row in enumerate(doc.items):
		if row.type == "Link" and row.link_type == "Report" and row.link_to == "Laporan Lembur":
			insert_at = idx
			break
	if insert_at is None:
		for idx, row in enumerate(doc.items):
			if row.type == "Section Break" and (row.label or "").strip() == "Reports":
				insert_at = idx + 1
				break

	row_doc = doc.append("items", new_row)
	if insert_at is not None:
		doc.items.pop()
		doc.items.insert(insert_at, row_doc)
	for idx, item in enumerate(doc.items, 1):
		item.idx = idx
	return True


def add_to_workspace(doc) -> bool:
	changed = False
	if not any(row.link_to == REPORT_NAME and row.type == "Report" for row in doc.shortcuts):
		insert_at = None
		for idx, row in enumerate(doc.shortcuts):
			if row.type == "Report" and row.link_to == "Laporan Lembur":
				insert_at = idx
				break
		shortcut_doc = doc.append(
			"shortcuts",
			{
				"color": "Teal",
				"doc_view": "",
				"label": REPORT_NAME,
				"link_to": REPORT_NAME,
				"type": "Report",
			},
		)
		if insert_at is not None:
			doc.shortcuts.pop()
			doc.shortcuts.insert(insert_at, shortcut_doc)
		for idx, item in enumerate(doc.shortcuts, 1):
			item.idx = idx
		changed = True

	if doc.content:
		try:
			blocks = json.loads(doc.content)
			if isinstance(blocks, list) and not any(
				isinstance(b, dict)
				and b.get("type") == "shortcut"
				and (b.get("data") or {}).get("shortcut_name") == REPORT_NAME
				for b in blocks
			):
				new_block = {
					"id": "scAttRep",
					"type": "shortcut",
					"data": {"shortcut_name": REPORT_NAME, "col": 4},
				}
				insert_at = next(
					(
						idx
						for idx, b in enumerate(blocks)
						if isinstance(b, dict)
						and b.get("type") == "shortcut"
						and (b.get("data") or {}).get("shortcut_name") == "Laporan Lembur"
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
