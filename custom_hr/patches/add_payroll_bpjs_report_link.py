"""Place Rekap BPJS under the Reports section of the native Payroll sidebar."""

import frappe

from custom_hr.patches.add_hrm_sidebar_links import add_links

REPORT = "Rekap BPJS"
REPORT_ANCHORS = ("Rekap PPh 21", "Salary Register")
REPORT_ROW = {"type": "Link", "label": REPORT, "link_type": "Report", "link_to": REPORT, "child": 1}


def execute():
	try:
		from frappe.desk.doctype.custom_sidebar.custom_sidebar import SITE_LAYER, get_customization
	except ImportError:
		return add_to_workspace_sidebar()

	existing = get_customization("Payroll", None)
	if not existing:
		return add_to_workspace_sidebar()

	doc = frappe.get_doc("Custom Sidebar", existing.name)
	rows = [r.as_dict() for r in doc.sidebar_items]
	if any(r.get("link_to") == REPORT for r in rows):
		return

	insert_at = len(rows)
	for anchor in REPORT_ANCHORS:
		idx = next((i for i, r in enumerate(rows) if r.get("link_to") == anchor), None)
		if idx is not None:
			insert_at = idx + 1
			break

	rows.insert(insert_at, {**REPORT_ROW, "added": 1})
	doc.set("sidebar_items", [])
	for idx, row in enumerate(rows, start=1):
		row.pop("idx", None)
		row.pop("name", None)
		row["idx"] = idx
		doc.append("sidebar_items", row)
	doc.save(ignore_permissions=True)


def add_to_workspace_sidebar():
	if not frappe.db.exists("Workspace Sidebar", "Payroll"):
		return
	doc = frappe.get_doc("Workspace Sidebar", "Payroll")
	if add_links(doc, [(REPORT, "Report", REPORT, "", "Salary Register")]):
		doc.flags.ignore_links = True
		doc.save(ignore_permissions=True)
