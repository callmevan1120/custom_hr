"""Align HRM Desk Sidebar and Dock with the latest ERPNext v16 model.

Top-level daily workflows sit directly below Home with Lucide icons, every collapsible
Section Break starts closed with hierarchy indent, open_in_new_tab is off, and HRM ships
as its own standalone Desk app (not mounted onto the Frappe HR Dock rail).
"""

import frappe

HEADER_ICON = "users-duotone"
DOCK_ICON = "users-soft"
DOCK_HOST = ""


def _section(label: str, icon: str, *, keep_closed: int = 1) -> dict:
	return {
		"type": "Section Break",
		"label": label,
		"link_type": "DocType",
		"link_to": None,
		"icon": icon,
		"indent": 1,
		"child": 0,
		"collapsible": 1,
		"keep_closed": keep_closed,
		"hidden": 0,
		"open_in_new_tab": 0,
	}


def _link(label: str, link_type: str, link_to: str, *, child: int = 1, icon: str = "") -> dict:
	return {
		"type": "Link",
		"label": label,
		"link_type": link_type,
		"link_to": link_to,
		"icon": icon,
		"indent": 0,
		"child": child,
		"collapsible": 1,
		"keep_closed": 0,
		"hidden": 0,
		"open_in_new_tab": 0,
	}


OPTIMIZED_LAYOUT = (
	_link("Home", "Workspace", "HRM", child=0, icon="house"),
	_link("Working Calendar", "Page", "leave-calendar", child=0, icon="calendar-days"),
	_link("Attendance", "DocType", "Attendance", child=0, icon="calendar-check"),
	_link("Perjalanan Dinas", "DocType", "Travel Request", child=0, icon="briefcase"),
	_link("Galeri Absensi", "Page", "employee-attendance-gallery", child=0, icon="images"),
	_link("Galeri Driver", "Page", "driver-position-gallery", child=0, icon="truck"),
	_link("Outlet", "DocType", "Outlet", child=0, icon="store"),
	_link("Pengajuan Lembur", "DocType", "Overtime Request", child=0, icon="calendar-clock"),
	_link("Overtime List", "DocType", "Overtime List", child=0, icon="clipboard-list"),
	_section("Laporan", "sheet"),
	_link("Laporan Attendance", "Report", "Laporan Attendance"),
	_link("Rekap Perjalanan Dinas", "Report", "Rekap Perjalanan Dinas"),
	_link("Laporan Lembur", "Report", "Laporan Lembur"),
	_link("Rekap Lembur Outlet", "Report", "Rekap Lembur Outlet"),
	_link("Rekap Lembur PH", "Report", "Rekap Lembur PH"),
	_link("Perhitungan Lembur", "Report", "Perhitungan Lembur"),
	_link("Rekap Gaji", "Report", "Rekap Gaji per Departemen"),
	_section("Grooming", "camera"),
	_link("Data Grooming", "DocType", "Grooming Check"),
	_link("Galeri Grooming", "Page", "grooming-gallery"),
	_link("Galeri Kuku", "Page", "grooming-kuku-gallery"),
	_section("BPJS", "shield-check"),
	_link("Bukti Bayar BPJS", "DocType", "BPJS Payment Proof"),
	_link("BPJS Gallery", "Page", "bpjs-proof-gallery"),
	_section("Pengaturan & Log", "database"),
	_link("HR Settings", "DocType", "HR Settings"),
	_link("Payroll Settings", "DocType", "Payroll Settings"),
	_link("Grooming Settings", "DocType", "Grooming Settings"),
	_link("Notifikasi Kontrak", "DocType", "Contract Notification Settings"),
	_link("Log Kontrak", "DocType", "Contract Notification Log"),
	_link("Monitor Aktivitas", "Page", "user-activity-monitor"),
	_link("Log Aktivitas", "DocType", "HRM User Activity Log"),
)

MANAGED_LINK_KEYS = {
	(row["link_type"], row["link_to"]) for row in OPTIMIZED_LAYOUT if row["type"] == "Link"
} | {
	# Replace legacy custom Perjalanan Dinas sidebar link with native Travel Request, and remove combined Rekap Lembur.
	("DocType", "Perjalanan Dinas"),
	("Report", "Rekap Lembur"),
}
MANAGED_SECTIONS = {
	"Absensi & Grooming",
	"Absensi & Outlet",
	"Outlet",
	"Grooming",
	"BPJS",
	"Lembur",
	"Reports",
	"Laporan",
	"Setup",
	"Pengaturan & Log",
}


def _row_signature(row) -> tuple:
	return (
		row.get("type"),
		row.get("label"),
		row.get("link_type"),
		row.get("link_to") or None,
		int(row.get("child") or 0),
		int(row.get("indent") or 0),
		int(row.get("keep_closed") or 0),
		int(row.get("open_in_new_tab") or 0),
		row.get("icon") or "",
	)


def apply_optimized_layout(doc) -> bool:
	"""Rebuild HRM sidebar with OPTIMIZED_LAYOUT while preserving any custom admin-added links at the end."""
	extras = []
	for row in doc.items or []:
		if row.type == "Section Break" and row.label in MANAGED_SECTIONS:
			continue
		if row.type == "Link" and (row.link_type, row.link_to) in MANAGED_LINK_KEYS:
			continue
		extras.append(
			{
				"type": row.type,
				"label": row.label,
				"link_type": row.link_type,
				"link_to": row.link_to,
				"icon": row.icon or "",
				"indent": int(row.indent or 0),
				"child": 0,
				"collapsible": int(row.collapsible or 0),
				"keep_closed": int(row.keep_closed or 0),
				"hidden": int(row.hidden or 0),
				"open_in_new_tab": int(row.open_in_new_tab or 0),
			}
		)

	target = [*OPTIMIZED_LAYOUT, *extras]
	current_sig = [_row_signature(r) for r in (doc.items or [])]
	target_sig = [_row_signature(r) for r in target]
	icon_changed = doc.meta.has_field("header_icon") and (doc.header_icon or "") != HEADER_ICON
	if current_sig == target_sig and not icon_changed:
		return False

	if doc.meta.has_field("header_icon"):
		doc.header_icon = HEADER_ICON
	doc.set("items", [])
	for idx, spec in enumerate(target, 1):
		row = doc.append("items", dict(spec))
		row.idx = idx
	return True


def ensure_hrm_dock() -> bool:
	"""Ensure custom_hr ships a standalone standard Dock entry (separate from Frappe HR)."""
	if not frappe.db.exists("DocType", "Dock"):
		return False

	expected_item = {
		"link_type": "Sidebar",
		"link_to": "HRM",
		"title": "HRM",
		"icon": DOCK_ICON,
		"added": 0,
		"hidden": 0,
	}
	expected_sig = [(expected_item["link_type"], expected_item["link_to"], expected_item["title"], expected_item["icon"], 0)]

	if frappe.db.exists("Dock", "custom_hr"):
		doc = frappe.get_doc("Dock", "custom_hr")
		current_sig = [
			(r.link_type, r.link_to, r.title, r.icon, int(r.hidden or 0))
			for r in (doc.items or [])
		]
		if doc.standard == 1 and (doc.mount_on or "") == DOCK_HOST and current_sig == expected_sig:
			return False
		doc.app = "custom_hr"
		doc.standard = 1
		doc.user = ""
		doc.mount_on = DOCK_HOST
		doc.set("items", [expected_item])
		doc.save(ignore_permissions=True)
		return True

	doc = frappe.new_doc("Dock")
	doc.app = "custom_hr"
	doc.standard = 1
	doc.user = ""
	doc.mount_on = DOCK_HOST
	doc.append("items", expected_item)
	doc.insert(ignore_permissions=True)
	return True


def execute():
	previous_developer_mode = frappe.conf.developer_mode
	previous_in_import = frappe.flags.in_import
	try:
		frappe.conf.developer_mode = 0
		frappe.flags.in_import = True
		if frappe.db.exists("DocType", "Sidebar") and frappe.db.exists("Sidebar", "HRM"):
			sb = frappe.get_doc("Sidebar", "HRM")
			if apply_optimized_layout(sb):
				sb.flags.ignore_links = True
				sb.save(ignore_permissions=True)
		elif frappe.db.exists("Workspace Sidebar", "HRM"):
			sb = frappe.get_doc("Workspace Sidebar", "HRM")
			if apply_optimized_layout(sb):
				sb.flags.ignore_links = True
				sb.save(ignore_permissions=True)
		ensure_hrm_dock()
	finally:
		frappe.conf.developer_mode = previous_developer_mode
		frappe.flags.in_import = previous_in_import
