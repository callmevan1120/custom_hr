"""Role-based row-level payroll access separation: Payroll PH (Non-Outlet) vs Payroll Outlet.

Scope precedence (Pola 1 — explicit Payroll role scopes down even if the user also has HR Manager):
- Administrator / System Manager -> all
- Both Payroll PH and Payroll Outlet -> all
- Payroll PH only -> ph (non-outlet employees / non-outlet companies)
- Payroll Outlet only -> outlet (employees with Employee.outlet / companies in Outlet)
- HR Manager (without either Payroll role) -> all
- Any other role (e.g. Employee / Employee Self Service / HR User) -> none (standard HRMS perms apply)
"""

from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.permissions import add_permission, update_permission_property
from frappe.utils import cint

ROLE_PAYROLL_PH = "Payroll PH"
ROLE_PAYROLL_OUTLET = "Payroll Outlet"
PAYROLL_ROLES = (ROLE_PAYROLL_PH, ROLE_PAYROLL_OUTLET)

SCOPE_ALL = "all"
SCOPE_PH = "ph"
SCOPE_OUTLET = "outlet"
SCOPE_NONE = "none"

PAYROLL_FULL_DOCTYPES = (
	"Payroll Entry",
	"Salary Slip",
	"Salary Structure",
	"Salary Structure Assignment",
	"Additional Salary",
)

PAYROLL_READ_ONLY_DOCTYPES = (
	"Salary Component",
	"Employee",
	"Company",
	"Department",
	"Outlet",
)

_FULL_PERM_PROPS = {
	"read": 1,
	"write": 1,
	"create": 1,
	"delete": 1,
	"submit": 1,
	"cancel": 1,
	"amend": 1,
	"print": 1,
	"email": 1,
	"report": 1,
	"export": 1,
	"share": 1,
}

_READ_PERM_PROPS = {
	"read": 1,
	"select": 1,
	"export": 1,
}


def user_payroll_scope(user: str | None = None) -> str:
	"""Return 'all', 'ph', 'outlet', or 'none' for the given user."""
	user = user or frappe.session.user
	if not user or user == "Administrator":
		return SCOPE_ALL
	roles = set(frappe.get_roles(user))
	if "System Manager" in roles:
		return SCOPE_ALL
	has_ph = ROLE_PAYROLL_PH in roles
	has_outlet = ROLE_PAYROLL_OUTLET in roles
	if has_ph and has_outlet:
		return SCOPE_ALL
	if has_ph:
		return SCOPE_PH
	if has_outlet:
		return SCOPE_OUTLET
	if "HR Manager" in roles:
		return SCOPE_ALL
	return SCOPE_NONE


def is_outlet_company(company: str | None) -> bool:
	if not company:
		return False
	return bool(
		frappe.db.sql(
			"SELECT 1 FROM `tabOutlet` WHERE company = %s OR name = %s LIMIT 1",
			(company, company),
		)
	)


def is_outlet_employee(employee: str | None, company: str | None = None) -> bool:
	if employee:
		row = frappe.db.get_value("Employee", employee, ["outlet", "company"], as_dict=True)
		if row:
			return bool((row.outlet or "").strip())
	return is_outlet_company(company)


def company_matches_payroll_scope(company: str | None, user: str | None = None) -> bool:
	scope = user_payroll_scope(user)
	if scope not in (SCOPE_PH, SCOPE_OUTLET):
		return True
	outlet = is_outlet_company(company)
	return outlet if scope == SCOPE_OUTLET else not outlet


def employee_matches_payroll_scope(
	employee: str | None,
	company: str | None = None,
	user: str | None = None,
) -> bool:
	scope = user_payroll_scope(user)
	if scope not in (SCOPE_PH, SCOPE_OUTLET):
		return True
	outlet = is_outlet_employee(employee, company=company)
	return outlet if scope == SCOPE_OUTLET else not outlet


def salary_structure_matches_payroll_scope(doc_or_dict, user: str | None = None) -> bool:
	scope = user_payroll_scope(user)
	if scope not in (SCOPE_PH, SCOPE_OUTLET):
		return True
	berlaku = (doc_or_dict.get("berlaku_untuk") or "").strip()
	if berlaku == "Khusus Outlet":
		return scope == SCOPE_OUTLET
	if berlaku == "Khusus Non-Outlet":
		return scope == SCOPE_PH
	if cint(doc_or_dict.get("lintas_company")):
		return True
	outlet = is_outlet_company(doc_or_dict.get("company"))
	return outlet if scope == SCOPE_OUTLET else not outlet


def company_scope_sql(company_col: str, user: str | None = None) -> str:
	"""SQL predicate restricting `company_col` to the user's payroll scope, or empty string when unrestricted."""
	scope = user_payroll_scope(user)
	if scope == SCOPE_OUTLET:
		return f"EXISTS (SELECT 1 FROM `tabOutlet` _po WHERE _po.company = {company_col} OR _po.name = {company_col})"
	if scope == SCOPE_PH:
		return f"NOT EXISTS (SELECT 1 FROM `tabOutlet` _po WHERE _po.company = {company_col} OR _po.name = {company_col})"
	return ""


def employee_scope_sql(emp_alias: str, user: str | None = None) -> str:
	"""SQL predicate on an already-joined `tabEmployee` alias (`emp_alias.outlet`), or empty string when unrestricted."""
	scope = user_payroll_scope(user)
	if scope == SCOPE_OUTLET:
		return f"COALESCE({emp_alias}.outlet, '') != ''"
	if scope == SCOPE_PH:
		return f"COALESCE({emp_alias}.outlet, '') = ''"
	return ""


def _employee_column_scope_sql(employee_col: str, user: str | None = None) -> str:
	scope = user_payroll_scope(user)
	if scope == SCOPE_OUTLET:
		return f"EXISTS (SELECT 1 FROM `tabEmployee` _pe WHERE _pe.name = {employee_col} AND COALESCE(_pe.outlet, '') != '')"
	if scope == SCOPE_PH:
		return f"EXISTS (SELECT 1 FROM `tabEmployee` _pe WHERE _pe.name = {employee_col} AND COALESCE(_pe.outlet, '') = '')"
	return ""


def _self_employee(user: str | None) -> str | None:
	if not user or user in ("Administrator", "Guest"):
		return None
	return frappe.db.get_value("Employee", {"user_id": user}, "name")


def require_company_payroll_scope(company: str | None, user: str | None = None) -> None:
	scope = user_payroll_scope(user)
	if scope in (SCOPE_PH, SCOPE_OUTLET) and not company_matches_payroll_scope(company, user=user):
		label = _("Payroll PH (Non-Outlet)") if scope == SCOPE_PH else _("Payroll Outlet")
		frappe.throw(
			_("Akses ditolak: peran Anda dibatasi hanya untuk {0} (company {1} di luar cakupan).").format(
				label, frappe.bold(company or "-")
			),
			frappe.PermissionError,
		)


def require_employee_payroll_scope(employee: str | None, company: str | None = None, user: str | None = None) -> None:
	scope = user_payroll_scope(user)
	if scope in (SCOPE_PH, SCOPE_OUTLET) and not employee_matches_payroll_scope(employee, company=company, user=user):
		label = _("Payroll PH (Non-Outlet)") if scope == SCOPE_PH else _("Payroll Outlet")
		frappe.throw(
			_("Akses ditolak: peran Anda dibatasi hanya untuk {0} (karyawan {1} di luar cakupan).").format(
				label, frappe.bold(employee or "-")
			),
			frappe.PermissionError,
		)


@frappe.whitelist(methods=["GET"])
def get_my_payroll_scope() -> dict:
	"""Return active user's payroll scope so client forms can filter/clear out-of-scope default values."""
	scope = user_payroll_scope()
	default_company = frappe.defaults.get_user_default("Company") or frappe.db.get_single_value(
		"Global Defaults", "default_company"
	)
	default_allowed = company_matches_payroll_scope(default_company) if default_company else True
	return {
		"scope": scope,
		"default_company": default_company if default_allowed else None,
		"default_company_allowed": bool(default_allowed),
	}


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def payroll_company_query(doctype, txt, searchfield, start, page_len, filters):
	"""Link query returning only Companies within the current user's payroll scope (PH vs Outlet)."""
	conditions = ["1=1"]
	params = {"txt": f"%{txt or ''}%", "start": cint(start), "page_len": cint(page_len) or 20}
	if scope_cond := company_scope_sql("c.name"):
		conditions.append(scope_cond)
	if txt:
		conditions.append("(c.name LIKE %(txt)s OR COALESCE(c.abbr, '') LIKE %(txt)s)")
	return frappe.db.sql(
		f"""
		SELECT c.name, c.abbr
		FROM `tabCompany` c
		WHERE {" AND ".join(conditions)}
		ORDER BY c.name ASC
		LIMIT %(page_len)s OFFSET %(start)s
		""",
		params,
	)


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def payroll_employee_query(doctype, txt, searchfield, start, page_len, filters):
	"""Link query returning only Employees within the current user's payroll scope (PH vs Outlet)."""
	filters = filters or {}
	conditions = ["1=1"]
	params = {"txt": f"%{txt or ''}%", "start": cint(start), "page_len": cint(page_len) or 20}
	if scope_cond := employee_scope_sql("e"):
		conditions.append(scope_cond)
	if filters.get("company"):
		conditions.append("e.company = %(company)s")
		params["company"] = filters["company"]
	if filters.get("status"):
		conditions.append("e.status = %(status)s")
		params["status"] = filters["status"]
	if txt:
		conditions.append(
			"(e.name LIKE %(txt)s OR COALESCE(e.employee_name, '') LIKE %(txt)s OR COALESCE(e.employee_number, '') LIKE %(txt)s)"
		)
	return frappe.db.sql(
		f"""
		SELECT e.name, e.employee_name, e.company
		FROM `tabEmployee` e
		WHERE {" AND ".join(conditions)}
		ORDER BY e.employee_name ASC, e.name ASC
		LIMIT %(page_len)s OFFSET %(start)s
		""",
		params,
	)


def _outlet_company_set() -> set[str]:
	rows = frappe.db.sql("SELECT name, company FROM `tabOutlet`", as_dict=True)
	out = set()
	for r in rows:
		if r.name:
			out.add(r.name)
		if r.company:
			out.add(r.company)
	return out


def _filter_payroll_report_result(res: dict, scope: str) -> dict:
	"""Drop rows outside the user's PH/Outlet scope from any Query/Script Report on a Payroll DocType."""
	rows = res.get("result")
	if not isinstance(rows, list) or not rows:
		return res

	columns = res.get("columns") or []
	emp_key = comp_key = pe_key = ss_key = None
	emp_idx = comp_idx = pe_idx = ss_idx = None
	for idx, col in enumerate(columns):
		if isinstance(col, dict):
			fname = col.get("fieldname")
			opts = col.get("options")
		elif isinstance(col, str):
			parts = col.split(":")
			fname = frappe.scrub(parts[0])
			opts = parts[1].split("/")[1] if len(parts) > 1 and "/" in parts[1] else None
		else:
			continue
		if emp_key is None and (opts == "Employee" or fname == "employee"):
			emp_key, emp_idx = fname, idx
		elif comp_key is None and (opts == "Company" or fname == "company"):
			comp_key, comp_idx = fname, idx
		elif pe_key is None and (opts == "Payroll Entry" or fname == "payroll_entry"):
			pe_key, pe_idx = fname, idx
		elif ss_key is None and (opts == "Salary Slip" or fname in ("salary_slip", "salary_slip_id")):
			ss_key, ss_idx = fname, idx

	def _val(row, key, idx):
		if isinstance(row, dict):
			return row.get(key) if key else None
		if isinstance(row, (list, tuple)) and idx is not None and idx < len(row):
			return row[idx]
		return None

	# Batch-resolve employees, payroll entries, and salary slips to avoid N+1 queries
	emps = {v for r in rows if (v := _val(r, emp_key, emp_idx))}
	pes = {v for r in rows if (v := _val(r, pe_key, pe_idx))}
	slips = {v for r in rows if (v := _val(r, ss_key, ss_idx))}

	emp_outlet = (
		dict(frappe.get_all("Employee", filters={"name": ["in", list(emps)]}, fields=["name", "outlet"], as_list=True))
		if emps
		else {}
	)
	pe_company = (
		dict(frappe.get_all("Payroll Entry", filters={"name": ["in", list(pes)]}, fields=["name", "company"], as_list=True))
		if pes
		else {}
	)
	slip_emp = (
		dict(frappe.get_all("Salary Slip", filters={"name": ["in", list(slips)]}, fields=["name", "employee"], as_list=True))
		if slips
		else {}
	)
	if slip_emp:
		extra_emps = set(slip_emp.values()) - set(emp_outlet)
		if extra_emps:
			emp_outlet.update(
				dict(frappe.get_all("Employee", filters={"name": ["in", list(extra_emps)]}, fields=["name", "outlet"], as_list=True))
			)

	outlet_companies = _outlet_company_set()
	want_outlet = scope == SCOPE_OUTLET

	filtered = []
	dropped = False
	for row in rows:
		emp = _val(row, emp_key, emp_idx)
		comp = _val(row, comp_key, comp_idx)
		pe = _val(row, pe_key, pe_idx)
		ss = _val(row, ss_key, ss_idx)

		if emp and emp in emp_outlet:
			is_out = bool((emp_outlet.get(emp) or "").strip())
			if is_out == want_outlet:
				filtered.append(row)
			else:
				dropped = True
		elif ss and ss in slip_emp:
			se = slip_emp[ss]
			is_out = bool((emp_outlet.get(se) or "").strip())
			if is_out == want_outlet:
				filtered.append(row)
			else:
				dropped = True
		elif pe and pe in pe_company:
			is_out = pe_company[pe] in outlet_companies
			if is_out == want_outlet:
				filtered.append(row)
			else:
				dropped = True
		elif comp:
			is_out = comp in outlet_companies
			if is_out == want_outlet:
				filtered.append(row)
			else:
				dropped = True
		else:
			# Summary/total row without entity identifiers: only keep if nothing was dropped
			if not dropped:
				filtered.append(row)

	return {**res, "result": filtered}


def _enforce_payroll_report_filter_scope(report_name: str | None, filters, user: str | None = None) -> tuple[str, str | None]:
	scope = user_payroll_scope(user)
	ref_doctype = frappe.get_cached_value("Report", report_name, "ref_doctype") if report_name else None
	if scope in (SCOPE_PH, SCOPE_OUTLET) and ref_doctype in PAYROLL_FULL_DOCTYPES:
		parsed_filters = json.loads(filters) if isinstance(filters, str) and filters.strip() else (filters or {})
		if isinstance(parsed_filters, dict):
			if parsed_filters.get("company"):
				require_company_payroll_scope(parsed_filters["company"], user=user)
			if parsed_filters.get("employee"):
				require_employee_payroll_scope(parsed_filters["employee"], user=user)
			if parsed_filters.get("payroll_entry"):
				pe_company = frappe.db.get_value("Payroll Entry", parsed_filters["payroll_entry"], "company")
				if pe_company:
					require_company_payroll_scope(pe_company, user=user)
	return scope, ref_doctype


@frappe.whitelist()
def scoped_query_report_run(
	report_name: str,
	filters: str | dict | None = None,
	user: str | None = None,
	ignore_prepared_report: bool = False,
	custom_columns: str | list | None = None,
	is_tree: bool = False,
	parent_field: str | None = None,
	are_default_filters: bool = True,
	js_filters: str | list | None = None,
) -> dict:
	"""Wrap frappe.desk.query_report.run to enforce PH/Outlet scope on all Payroll reports."""
	from frappe.desk.query_report import _run

	scope, ref_doctype = _enforce_payroll_report_filter_scope(report_name, filters)
	if scope in (SCOPE_PH, SCOPE_OUTLET) and ref_doctype in PAYROLL_FULL_DOCTYPES:
		res = _run(
			report_name=report_name,
			filters=filters,
			ignore_prepared_report=ignore_prepared_report,
			custom_columns=custom_columns,
			is_tree=is_tree,
			parent_field=parent_field,
			are_default_filters=are_default_filters,
			js_filters=js_filters,
		)
		return _filter_payroll_report_result(res, scope)

	return _run(
		report_name=report_name,
		filters=filters,
		ignore_prepared_report=ignore_prepared_report,
		custom_columns=custom_columns,
		is_tree=is_tree,
		parent_field=parent_field,
		are_default_filters=are_default_filters,
		js_filters=js_filters,
	)


def _scoped_export_query(form_params, csv_params, populate_response: bool = True):
	"""Thread-safe scoped copy of frappe.desk.query_report._export_query using scoped_query_report_run."""
	from frappe.desk.query_report import add_total_row, build_xlsx_data, format_fields, valid_report_name
	from frappe.desk.utils import get_csv_bytes, provide_binary_file
	from frappe.utils import sbool
	from frappe.utils.xlsxutils import handle_html, make_xlsx

	report_name = form_params.report_name
	file_format_type = form_params.file_format_type
	custom_columns = frappe.parse_json(form_params.custom_columns or "[]")
	include_indentation = form_params.include_indentation
	include_filters = form_params.include_filters
	visible_idx = form_params.visible_idx or []
	ignore_visible_idx = sbool(form_params.get("ignore_visible_idx"))
	include_hidden_columns = form_params.include_hidden_columns

	if isinstance(visible_idx, str):
		visible_idx = json.loads(visible_idx)

	data = scoped_query_report_run(
		report_name=report_name,
		filters=form_params.filters,
		custom_columns=custom_columns,
		are_default_filters=False,
	)
	data = frappe._dict(data)
	data.report_name = report_name
	data.filters = form_params.filters
	data.applied_filters = form_params.applied_filters

	if not data.columns:
		frappe.respond_as_web_page(
			_("No data to export"),
			_("You can try changing the filters of your report."),
		)
		return

	has_total_row = cint(data.get("add_total_row"))
	if visible_idx and not ignore_visible_idx:
		row_count = len(data.result)
		filtered_result = [data.result[idx] for idx in visible_idx if 0 <= idx < row_count]
		if has_total_row:
			filtered_result = add_total_row(filtered_result, data.columns)
		data["result"] = filtered_result

	format_fields(data, file_format_type)
	xlsx_data, column_widths, styles = build_xlsx_data(
		data,
		include_indentation=include_indentation,
		include_filters=include_filters,
		include_hidden_columns=include_hidden_columns,
		build_styles=file_format_type == "Excel",
	)

	if file_format_type == "CSV":
		file_extension = "csv"
		content = get_csv_bytes(
			[[handle_html(v) if isinstance(v, str) else v for v in r] for r in xlsx_data],
			csv_params,
		)
	elif file_format_type == "Excel":
		file_extension = "xlsx"
		content = make_xlsx(
			xlsx_data,
			report_name,
			column_widths=column_widths,
			styles=styles,
		).getvalue()
	else:
		frappe.throw(
			title=_("Unsupported file format: {0}").format(file_format_type),
			msg=_("Only CSV and Excel formats are supported for export"),
		)

	if include_filters:
		for value in (data.filters or {}).values():
			suffix = ""
			if isinstance(value, list):
				suffix = "_" + ",".join(value)
			elif isinstance(value, str) and value not in {"Yes", "No"}:
				suffix = f"_{value}"
			if valid_report_name(report_name, suffix):
				report_name += suffix

	if not populate_response:
		return report_name, file_extension, content

	provide_binary_file(_(report_name), file_extension, content)


def scoped_run_export_query_job(user: str, user_email: str, form_params, csv_params):
	"""Background export job running under the requesting user's PH/Outlet payroll scope."""
	from frappe.desk.utils import send_report_email

	prev_user = frappe.session.user
	try:
		frappe.set_user(user)
		out = _scoped_export_query(frappe._dict(form_params), csv_params, populate_response=False)
		if not out:
			return
		report_name, file_extension, content = out
		send_report_email(
			user_email, report_name, file_extension, content, attached_to_name=form_params.get("report_name")
		)
	finally:
		frappe.set_user(prev_user)


@frappe.whitelist()
def scoped_export_query():
	"""Wrap frappe.desk.query_report.export_query to enforce PH/Outlet scope on Payroll report exports."""
	from frappe.desk.query_report import clean_params, export_query as native_export_query, parse_json
	from frappe.desk.utils import pop_csv_params

	form_params = frappe._dict(frappe.local.form_dict)
	csv_params = pop_csv_params(form_params)
	clean_params(form_params)
	parse_json(form_params)
	report_name = form_params.report_name
	scope, ref_doctype = _enforce_payroll_report_filter_scope(report_name, form_params.filters)
	if scope not in (SCOPE_PH, SCOPE_OUTLET) or ref_doctype not in PAYROLL_FULL_DOCTYPES:
		return native_export_query()

	frappe.permissions.can_export(ref_doctype, raise_exception=True)
	if cint(form_params.export_in_background):
		user = frappe.session.user
		user_email = frappe.get_cached_value("User", user, "email")
		frappe.enqueue(
			"custom_hr.services.payroll_access.scoped_run_export_query_job",
			user=user,
			user_email=user_email,
			form_params=dict(form_params),
			csv_params=csv_params,
			queue="long",
			now=frappe.flags.in_test,
		)
		frappe.msgprint(
			_(
				"Your report is being generated in the background. You will receive an email on {0} with a download link once it is ready."
			).format(user_email)
		)
		return

	return _scoped_export_query(form_params, csv_params)


# ----------------------------------------------------------------------------
# Row-level permission hooks (permission_query_conditions & has_permission)
# ----------------------------------------------------------------------------


def payroll_entry_permission_query(user: str | None = None) -> str:
	scope = user_payroll_scope(user)
	if scope in (SCOPE_ALL, SCOPE_NONE):
		return ""
	return company_scope_sql("`tabPayroll Entry`.company", user=user)


def payroll_entry_has_permission(doc, ptype: str = "read", user: str | None = None) -> bool:
	# Frappe v16 has_controller_permissions treats any falsy return (including None) as denied.
	scope = user_payroll_scope(user)
	if scope in (SCOPE_ALL, SCOPE_NONE) or not doc:
		return True
	if not doc.get("company"):
		return True
	return company_matches_payroll_scope(doc.get("company"), user=user)


def salary_slip_permission_query(user: str | None = None) -> str:
	scope = user_payroll_scope(user)
	if scope in (SCOPE_ALL, SCOPE_NONE):
		return ""
	cond = _employee_column_scope_sql("`tabSalary Slip`.employee", user=user)
	self_emp = _self_employee(user or frappe.session.user)
	if self_emp:
		return f"({cond} OR `tabSalary Slip`.employee = {frappe.db.escape(self_emp)})"
	return cond


def salary_slip_has_permission(doc, ptype: str = "read", user: str | None = None) -> bool:
	scope = user_payroll_scope(user)
	if scope in (SCOPE_ALL, SCOPE_NONE) or not doc:
		return True
	if ptype in ("read", "print", "email"):
		self_emp = _self_employee(user or frappe.session.user)
		if self_emp and doc.get("employee") == self_emp:
			return True
	if not doc.get("employee") and not doc.get("company"):
		return True
	return employee_matches_payroll_scope(doc.get("employee"), company=doc.get("company"), user=user)


def salary_structure_permission_query(user: str | None = None) -> str:
	scope = user_payroll_scope(user)
	if scope in (SCOPE_ALL, SCOPE_NONE):
		return ""
	t = "`tabSalary Structure`"
	if scope == SCOPE_OUTLET:
		return (
			f"(COALESCE({t}.berlaku_untuk, '') = 'Khusus Outlet' "
			f"OR (COALESCE({t}.berlaku_untuk, '') != 'Khusus Non-Outlet' "
			f"AND (COALESCE({t}.lintas_company, 0) = 1 OR {company_scope_sql(f'{t}.company', user=user)})))"
		)
	return (
		f"(COALESCE({t}.berlaku_untuk, '') = 'Khusus Non-Outlet' "
		f"OR (COALESCE({t}.berlaku_untuk, '') != 'Khusus Outlet' "
		f"AND (COALESCE({t}.lintas_company, 0) = 1 OR {company_scope_sql(f'{t}.company', user=user)})))"
	)


def salary_structure_has_permission(doc, ptype: str = "read", user: str | None = None) -> bool:
	scope = user_payroll_scope(user)
	if scope in (SCOPE_ALL, SCOPE_NONE) or not doc:
		return True
	if not doc.get("company") and not (doc.get("berlaku_untuk") or "").strip():
		return True
	return salary_structure_matches_payroll_scope(doc, user=user)


def _employee_doc_permission_query(doctype: str, user: str | None = None) -> str:
	scope = user_payroll_scope(user)
	if scope in (SCOPE_ALL, SCOPE_NONE):
		return ""
	return _employee_column_scope_sql(f"`tab{doctype}`.employee", user=user)


def _employee_doc_has_permission(doc, ptype: str = "read", user: str | None = None) -> bool:
	scope = user_payroll_scope(user)
	if scope in (SCOPE_ALL, SCOPE_NONE) or not doc:
		return True
	if not doc.get("employee") and not doc.get("company"):
		return True
	return employee_matches_payroll_scope(doc.get("employee"), company=doc.get("company"), user=user)


def ssa_permission_query(user: str | None = None) -> str:
	return _employee_doc_permission_query("Salary Structure Assignment", user=user)


def ssa_has_permission(doc, ptype: str = "read", user: str | None = None) -> bool:
	return _employee_doc_has_permission(doc, ptype=ptype, user=user)


def additional_salary_permission_query(user: str | None = None) -> str:
	return _employee_doc_permission_query("Additional Salary", user=user)


def additional_salary_has_permission(doc, ptype: str = "read", user: str | None = None) -> bool:
	return _employee_doc_has_permission(doc, ptype=ptype, user=user)


# ----------------------------------------------------------------------------
# Document validation hook (blocks saving/submitting docs outside user's scope)
# ----------------------------------------------------------------------------


def validate_payroll_doc_scope(doc, method=None) -> None:
	"""Reject creating/updating payroll documents outside the active user's PH/Outlet scope."""
	if frappe.flags.in_patch or frappe.flags.in_migrate or frappe.flags.ignore_permissions:
		return
	scope = user_payroll_scope()
	if scope not in (SCOPE_PH, SCOPE_OUTLET):
		return
	dt = doc.doctype
	if dt == "Payroll Entry":
		require_company_payroll_scope(doc.get("company"))
	elif dt in ("Salary Slip", "Salary Structure Assignment", "Additional Salary"):
		require_employee_payroll_scope(doc.get("employee"), company=doc.get("company"))
	elif dt == "Salary Structure":
		if not salary_structure_matches_payroll_scope(doc):
			label = _("Payroll PH (Non-Outlet)") if scope == SCOPE_PH else _("Payroll Outlet")
			frappe.throw(
				_("Akses ditolak: Salary Structure ini di luar cakupan {0}.").format(label),
				frappe.PermissionError,
			)


# ----------------------------------------------------------------------------
# Idempotent setup for Roles & Custom DocPerms (after_migrate / after_sync)
# ----------------------------------------------------------------------------


def _ensure_role(role_name: str) -> None:
	if frappe.db.exists("Role", role_name):
		return
	frappe.get_doc({"doctype": "Role", "role_name": role_name, "desk_access": 1}).insert(ignore_permissions=True)


def _ensure_role_perms(doctype: str, role: str, props: dict[str, int]) -> None:
	if not frappe.db.exists("DocType", doctype):
		return
	existing = frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": role, "permlevel": 0})
	if not existing:
		add_permission(doctype, role, permlevel=0)
	for prop, value in props.items():
		update_permission_property(doctype, role, 0, prop, value, validate=False)


def setup_payroll_roles_and_permissions() -> None:
	"""Create Payroll PH & Payroll Outlet roles and attach Custom DocPerms without disturbing existing roles."""
	for role in PAYROLL_ROLES:
		_ensure_role(role)

	for dt in PAYROLL_FULL_DOCTYPES:
		for role in PAYROLL_ROLES:
			_ensure_role_perms(dt, role, _FULL_PERM_PROPS)

	for role in PAYROLL_ROLES:
		_ensure_role_perms("Bulk Salary Structure Assignment", role, {"read": 1, "write": 1, "create": 1})

	for dt in PAYROLL_READ_ONLY_DOCTYPES:
		for role in PAYROLL_ROLES:
			_ensure_role_perms(dt, role, _READ_PERM_PROPS)

	# Ensure Payroll Settings has read permission (single doctype, no select needed)
	for role in PAYROLL_ROLES:
		_ensure_role_perms("Payroll Settings", role, {"read": 1})
		# Payroll PH/Outlet need read+report on Overtime Request to run Rekap Lembur (row-scoped in api/overtime.py).
		_ensure_role_perms("Overtime Request", role, {"read": 1, "report": 1, "export": 1})

	# Ensure custom Payroll Pages & Reports include both roles in DB as well
	for page_name in ("payroll-period-input", "payroll-thr"):
		if frappe.db.exists("Page", page_name):
			page = frappe.get_doc("Page", page_name)
			existing_roles = {r.role for r in page.roles}
			changed = False
			for role in PAYROLL_ROLES:
				if role not in existing_roles:
					page.append("roles", {"role": role})
					changed = True
			if changed:
				page.save(ignore_permissions=True)

	scoped_reports = {
		"Rekap BPJS": PAYROLL_ROLES,
		"Rekap Gaji Format Sheet": PAYROLL_ROLES,
		"Rekap Gaji per Departemen": PAYROLL_ROLES,
		"Rekap PPh 21": PAYROLL_ROLES,
		"Rekap Lembur Outlet": (ROLE_PAYROLL_OUTLET,),
		"Rekap Lembur PH": (ROLE_PAYROLL_PH,),
	}
	for report_name, roles in scoped_reports.items():
		if frappe.db.exists("Report", report_name):
			rep = frappe.get_doc("Report", report_name)
			existing_roles = {r.role for r in rep.roles}
			changed = False
			for role in roles:
				if role not in existing_roles:
					rep.append("roles", {"role": role})
					changed = True
			if changed:
				rep.save(ignore_permissions=True)
