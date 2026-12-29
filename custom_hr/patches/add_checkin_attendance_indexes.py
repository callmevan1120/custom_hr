"""Add database indexes on Employee Checkin and Attendance to prevent full-table scans and locks."""

import frappe

# Single-column custom fields whose search_index=1 is also declared in fixtures/custom_field.json.
CUSTOM_FIELD_INDEXES = (
	("Employee Checkin", "paired_checkin"),
	("Attendance", "source_checkin"),
	("Attendance", "source_checkout"),
)

# Composite indexes are never dropped by Frappe single-field schema sync on future bench migrate.
COMPOSITE_INDEXES = (
	("Employee Checkin", "idx_checkin_emp_log_time", ("employee", "log_type", "time")),
	(
		"Employee Checkin",
		"idx_checkin_attendance_skip",
		("attendance", "skip_auto_attendance", "attendance_source", "log_type"),
	),
	("Employee Checkin", "idx_checkin_device_id", ("device_id", "employee")),
	("Attendance", "idx_attendance_emp_date", ("employee", "attendance_date")),
)


def _has_leading_index(table: str, column: str) -> bool:
	return bool(
		frappe.db.sql(
			f"SHOW INDEX FROM `{table}` WHERE Column_name = %s AND Seq_in_index = 1",
			(column,),
		)
	)


def execute():
	for doctype, fieldname in CUSTOM_FIELD_INDEXES:
		if not frappe.db.has_column(doctype, fieldname):
			continue
		cf_name = f"{doctype}-{fieldname}"
		if frappe.db.exists("Custom Field", cf_name):
			frappe.db.set_value("Custom Field", cf_name, "search_index", 1, update_modified=False)
		table = f"tab{doctype}"
		if not _has_leading_index(table, fieldname):
			frappe.db.add_index(doctype, [fieldname])

	for doctype, index_name, columns in COMPOSITE_INDEXES:
		if all(frappe.db.has_column(doctype, col) for col in columns):
			frappe.db.add_index(doctype, list(columns), index_name=index_name)
