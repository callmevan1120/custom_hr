import frappe

WORKSPACE = "Payroll"
ANCHOR_LINK = "payroll-period-input"
FALLBACK_ANCHOR = "Additional Salary"
PAGE_NAME = "payroll-thr"
LABEL = "Hitung & Generate THR"
ICON = "gift"


def ensure_thr_salary_component():
	if frappe.db.exists("Salary Component", "THR"):
		return
	doc = frappe.get_doc(
		{
			"doctype": "Salary Component",
			"salary_component": "THR",
			"salary_component_abbr": "THR",
			"type": "Earning",
			"is_tax_applicable": 1,
			"depends_on_payment_days": 0,
			"remove_if_zero_valued": 1,
			"round_to_the_nearest_integer": 1,
		}
	)
	doc.insert(ignore_permissions=True)


def _sync_custom_sidebar():
	try:
		from frappe.desk.doctype.custom_sidebar.custom_sidebar import get_customization
	except Exception:
		return False

	existing = get_customization(WORKSPACE, None)
	if not existing:
		return False

	doc = frappe.get_doc("Custom Sidebar", existing.name)
	rows = [row.as_dict() for row in doc.sidebar_items]
	if any(r.get("link_to") == PAGE_NAME for r in rows):
		return True

	new_row = {
		"type": "Link",
		"label": LABEL,
		"link_type": "Page",
		"link_to": PAGE_NAME,
		"icon": ICON,
		"child": 1,
		"added": 1,
	}

	insert_at = None
	for anchor in (ANCHOR_LINK, FALLBACK_ANCHOR):
		for idx, row in enumerate(rows):
			if row.get("link_to") == anchor or row.get("label") == anchor:
				insert_at = idx + 1
				break
		if insert_at is not None:
			break

	if insert_at is None:
		rows.append(new_row)
	else:
		rows.insert(insert_at, new_row)

	doc.set("sidebar_items", [])
	for idx, row in enumerate(rows, start=1):
		row.pop("idx", None)
		row.pop("name", None)
		row["idx"] = idx
		doc.append("sidebar_items", row)
	doc.save(ignore_permissions=True)
	return True


def _sync_workspace_sidebar():
	if not frappe.db.exists("Workspace Sidebar", WORKSPACE):
		return
	from custom_hr.patches.add_hrm_sidebar_links import add_links

	doc = frappe.get_doc("Workspace Sidebar", WORKSPACE)
	changed = add_links(doc, [(LABEL, "Page", PAGE_NAME, ICON, ANCHOR_LINK)])
	if changed:
		doc.save(ignore_permissions=True)


def execute():
	ensure_thr_salary_component()
	if not _sync_custom_sidebar():
		_sync_workspace_sidebar()
	frappe.db.commit()
