"""Add BPJS section (Bukti Bayar BPJS list + BPJS Gallery page) to HRM Sidebar and Workspace."""

import json

import frappe

SECTION_LABEL = "BPJS"
LIST_LABEL = "Bukti Bayar BPJS"
DOCTYPE = "BPJS Payment Proof"
GALLERY_LABEL = "BPJS Gallery"
GALLERY_PAGE = "bpjs-proof-gallery"

SECTION_ROWS = (
	{
		"type": "Section Break",
		"label": SECTION_LABEL,
		"link_type": "DocType",
		"icon": "shield-check",
		"indent": 1,
		"child": 0,
		"collapsible": 1,
		"hidden": 0,
		"open_in_new_tab": 1,
	},
	{
		"type": "Link",
		"label": LIST_LABEL,
		"link_type": "DocType",
		"link_to": DOCTYPE,
		"icon": "",
		"indent": 0,
		"child": 1,
		"collapsible": 1,
		"hidden": 0,
		"open_in_new_tab": 1,
	},
	{
		"type": "Link",
		"label": GALLERY_LABEL,
		"link_type": "Page",
		"link_to": GALLERY_PAGE,
		"icon": "",
		"indent": 0,
		"child": 1,
		"collapsible": 1,
		"hidden": 0,
		"open_in_new_tab": 1,
	},
)


def _is_bpjs_section_ready(rows) -> bool:
	sec_idx = next(
		(i for i, row in enumerate(rows) if row.type == "Section Break" and row.label == SECTION_LABEL),
		None,
	)
	if sec_idx is None:
		return False
	has_list = any(row.link_type == "DocType" and row.link_to == DOCTYPE for row in rows[sec_idx + 1 :])
	has_gallery = any(row.link_type == "Page" and row.link_to == GALLERY_PAGE for row in rows[sec_idx + 1 :])
	return has_list and has_gallery


def add_to_sidebar(doc) -> bool:
	rows = doc.items or []
	if _is_bpjs_section_ready(rows):
		return False

	# Remove any earlier ungrouped BPJS entries before inserting the clean grouped BPJS section.
	for row in list(rows):
		if (
			(row.type == "Section Break" and row.label == SECTION_LABEL)
			or (row.link_type == "DocType" and row.link_to == DOCTYPE)
			or (row.link_type == "Page" and row.link_to == GALLERY_PAGE)
		):
			doc.items.remove(row)

	# Insert right before "Lembur" section (or right after "Outlet" link if "Lembur" is absent).
	anchor = next(
		(i for i, row in enumerate(doc.items) if row.type == "Section Break" and row.label == "Lembur"),
		None,
	)
	if anchor is None:
		anchor = next(
			(i + 1 for i, row in enumerate(doc.items) if row.link_type == "DocType" and row.link_to == "Outlet"),
			len(doc.items),
		)

	inserted = []
	for spec in SECTION_ROWS:
		row = doc.append("items", dict(spec))
		doc.items.remove(row)
		inserted.append(row)

	for offset, row in enumerate(inserted):
		doc.items.insert(anchor + offset, row)

	for idx, item in enumerate(doc.items, 1):
		item.idx = idx
	return True


def add_to_workspace(doc) -> bool:
	changed = False
	shortcuts_to_add = (
		("scBpjsProof", LIST_LABEL, DOCTYPE, "DocType", "List"),
		("scBpjsGallery", GALLERY_LABEL, GALLERY_PAGE, "Page", ""),
	)
	for block_id, label, link_to, link_type, doc_view in shortcuts_to_add:
		if not any(row.link_to == link_to and row.type == link_type for row in doc.shortcuts):
			doc.append(
				"shortcuts",
				{
					"color": "Green",
					"doc_view": doc_view,
					"label": label,
					"link_to": link_to,
					"type": link_type,
				},
			)
			changed = True

		if doc.content:
			try:
				blocks = json.loads(doc.content)
				if isinstance(blocks, list) and not any(
					isinstance(b, dict)
					and b.get("type") == "shortcut"
					and (b.get("data") or {}).get("shortcut_name") == label
					for b in blocks
				):
					new_block = {
						"id": block_id,
						"type": "shortcut",
						"data": {"shortcut_name": label, "col": 4},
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

	if changed:
		for idx, item in enumerate(doc.shortcuts, 1):
			item.idx = idx
	return changed


def execute():
	if not frappe.db.exists("DocType", DOCTYPE):
		return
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
				ws.save(ignore_permissions=True)
	finally:
		frappe.conf.developer_mode = previous_developer_mode
		frappe.flags.in_import = previous_in_import
