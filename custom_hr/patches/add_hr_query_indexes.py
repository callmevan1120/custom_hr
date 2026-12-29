"""Add secondary and composite indexes across hot-path HR tables to eliminate full scans."""

import frappe

# Single-column custom fields whose search_index=1 is also declared in fixtures/custom_field.json.
CUSTOM_FIELD_INDEXES = (
	("Attendance", "overtime_request"),
	("Attendance", "grooming_check"),
	("Employee", "outlet"),
)

# Composite indexes are never dropped by Frappe single-field schema sync on future bench migrate.
COMPOSITE_INDEXES = (
	("Overtime Request Employee", "idx_otre_emp_parenttype_shift", ("employee", "parenttype", "shift")),
	("Overtime Request", "idx_otr_date_docstatus", ("date", "docstatus")),
	("Employee", "idx_emp_user_status", ("user_id", "status")),
	("Employee", "idx_emp_outlet_status", ("outlet", "status")),
	("Grooming Check", "idx_grooming_emp_date_mod", ("employee", "grooming_date", "modified")),
	("Travel Request", "idx_tr_docstatus_dates", ("docstatus", "from_date", "to_date")),
	("Travel Request", "idx_tr_emp_docstatus", ("employee", "docstatus")),
	("Perjalanan Dinas Employee", "idx_pde_emp_ptype_parent", ("employee", "parenttype", "parent")),
	("Salary Structure Assignment", "idx_ssa_emp_doc_from", ("employee", "docstatus", "from_date")),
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
		if not frappe.db.table_exists(doctype) or not frappe.db.has_column(doctype, fieldname):
			continue
		cf_name = f"{doctype}-{fieldname}"
		if frappe.db.exists("Custom Field", cf_name):
			frappe.db.set_value("Custom Field", cf_name, "search_index", 1, update_modified=False)
		table = f"tab{doctype}"
		if not _has_leading_index(table, fieldname):
			frappe.db.add_index(doctype, [fieldname])

	for doctype, index_name, columns in COMPOSITE_INDEXES:
		if frappe.db.table_exists(doctype) and all(frappe.db.has_column(doctype, col) for col in columns):
			frappe.db.add_index(doctype, list(columns), index_name=index_name)
