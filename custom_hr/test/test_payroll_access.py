"""Tests for role-based payroll separation: Payroll PH (Non-Outlet) vs Payroll Outlet."""

import unittest

import frappe
from frappe.utils import today

from custom_hr.api.payroll_bulk import get_bulk_targets, get_preflight
from custom_hr.api.payroll_input import get_period_input, save_period_input
from custom_hr.api.payroll_thr import get_thr_preview, save_thr
from custom_hr.services.payroll_access import (
	ROLE_PAYROLL_OUTLET,
	ROLE_PAYROLL_PH,
	SCOPE_ALL,
	SCOPE_NONE,
	SCOPE_OUTLET,
	SCOPE_PH,
	get_my_payroll_scope,
	payroll_company_query,
	payroll_employee_query,
	salary_slip_has_permission,
	scoped_query_report_run,
	setup_payroll_roles_and_permissions,
	user_payroll_scope,
)


def _make_user(email: str, roles: list[str]) -> str:
	if frappe.db.exists("User", email):
		doc = frappe.get_doc("User", email)
		doc.set("roles", [{"role": r} for r in roles])
		doc.save(ignore_permissions=True)
		return email
	doc = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": email.split("@")[0],
			"enabled": 1,
			"send_welcome_email": 0,
			"roles": [{"role": r} for r in roles],
		}
	)
	doc.insert(ignore_permissions=True)
	return email


class TestPayrollAccess(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(self._cleanup)
		setup_payroll_roles_and_permissions()

		self.ph_emp = frappe.db.sql(
			"""
			SELECT e.name, e.company
			FROM `tabEmployee` e
			JOIN `tabSalary Structure Assignment` ssa ON ssa.employee = e.name AND ssa.docstatus = 1
			WHERE e.status = 'Active' AND COALESCE(e.outlet, '') = ''
			LIMIT 1
			""",
			as_dict=True,
		)
		self.ph_emp = self.ph_emp[0] if self.ph_emp else None
		self.outlet_emp = frappe.db.sql(
			"""
			SELECT e.name, e.company, e.outlet
			FROM `tabEmployee` e
			JOIN `tabSalary Structure Assignment` ssa ON ssa.employee = e.name AND ssa.docstatus = 1
			WHERE e.status = 'Active' AND COALESCE(e.outlet, '') != ''
			LIMIT 1
			""",
			as_dict=True,
		)
		self.outlet_emp = self.outlet_emp[0] if self.outlet_emp else None
		self.assertTrue(self.ph_emp, "needs an active non-outlet (PH) employee with Salary Structure Assignment")
		self.assertTrue(self.outlet_emp, "needs an active outlet employee with Salary Structure Assignment")

		self.user_hr_only = _make_user("test.hr.only@example.com", ["HR User"])
		self.user_hr_ph = _make_user("test.hr.ph@example.com", ["HR User", ROLE_PAYROLL_PH])
		self.user_hr_outlet = _make_user("test.hr.outlet@example.com", ["HR User", ROLE_PAYROLL_OUTLET])
		self.user_hr_both = _make_user("test.hr.both@example.com", ["HR User", ROLE_PAYROLL_PH, ROLE_PAYROLL_OUTLET])
		self.user_mgr_pure = _make_user("test.mgr.pure@example.com", ["HR Manager"])
		self.user_mgr_ph = _make_user("test.mgr.ph@example.com", ["HR Manager", ROLE_PAYROLL_PH])
		self.user_mgr_outlet = _make_user("test.mgr.outlet@example.com", ["HR Manager", ROLE_PAYROLL_OUTLET])
		self.user_sys_ph = _make_user("test.sys.ph@example.com", ["System Manager", ROLE_PAYROLL_PH])

		self.component = frappe.db.get_value("Salary Component", {"disabled": 0}, "name")
		self.assertTrue(self.component)

	def _cleanup(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def test_role_scope_precedence_matrix(self):
		self.assertEqual(user_payroll_scope("Administrator"), SCOPE_ALL)
		self.assertEqual(user_payroll_scope(self.user_hr_only), SCOPE_NONE)
		self.assertEqual(user_payroll_scope(self.user_hr_ph), SCOPE_PH)
		self.assertEqual(user_payroll_scope(self.user_hr_outlet), SCOPE_OUTLET)
		self.assertEqual(user_payroll_scope(self.user_hr_both), SCOPE_ALL)
		self.assertEqual(user_payroll_scope(self.user_mgr_pure), SCOPE_ALL)
		# Pola 1: explicit Payroll role scopes down even when combined with HR Manager
		self.assertEqual(user_payroll_scope(self.user_mgr_ph), SCOPE_PH)
		self.assertEqual(user_payroll_scope(self.user_mgr_outlet), SCOPE_OUTLET)
		# System Manager always retains full access
		self.assertEqual(user_payroll_scope(self.user_sys_ph), SCOPE_ALL)

	def test_hr_user_alone_has_no_payroll_access(self):
		frappe.set_user(self.user_hr_only)
		self.assertFalse(frappe.has_permission("Payroll Entry", "read"))
		self.assertFalse(frappe.has_permission("Additional Salary", "read"))
		self.assertFalse(frappe.has_permission("Salary Structure", "read"))

	def test_salary_structure_list_and_doc_permissions_are_scoped(self):
		for ph_user in (self.user_hr_ph, self.user_mgr_ph):
			with self.subTest(user=ph_user):
				frappe.set_user(ph_user)
				names = set(frappe.get_list("Salary Structure", pluck="name"))
				if frappe.db.exists("Salary Structure", "Gaji PH"):
					self.assertIn("Gaji PH", names)
				self.assertNotIn("Gaji Outlet", names)
				self.assertNotIn("Gaji Harian Outlet", names)

		for outlet_user in (self.user_hr_outlet, self.user_mgr_outlet):
			with self.subTest(user=outlet_user):
				frappe.set_user(outlet_user)
				names = set(frappe.get_list("Salary Structure", pluck="name"))
				self.assertNotIn("Gaji PH", names)
				if frappe.db.exists("Salary Structure", "Gaji Outlet"):
					self.assertIn("Gaji Outlet", names)

		for full_user in (self.user_mgr_pure, self.user_hr_both):
			with self.subTest(user=full_user):
				frappe.set_user(full_user)
				names = set(frappe.get_list("Salary Structure", pluck="name"))
				if frappe.db.exists("Salary Structure", "Gaji PH"):
					self.assertIn("Gaji PH", names)
				if frappe.db.exists("Salary Structure", "Gaji Outlet"):
					self.assertIn("Gaji Outlet", names)

	def test_additional_salary_list_permission_and_write_enforcement(self):
		ph_as = frappe.get_doc(
			{
				"doctype": "Additional Salary",
				"employee": self.ph_emp.name,
				"company": self.ph_emp.company,
				"salary_component": self.component,
				"amount": 100000,
				"payroll_date": today(),
			}
		).insert(ignore_permissions=True)

		outlet_as = frappe.get_doc(
			{
				"doctype": "Additional Salary",
				"employee": self.outlet_emp.name,
				"company": self.outlet_emp.company,
				"salary_component": self.component,
				"amount": 100000,
				"payroll_date": today(),
			}
		).insert(ignore_permissions=True)

		# HR Manager + Payroll PH: sees PH only, blocked from reading or creating Outlet
		frappe.set_user(self.user_mgr_ph)
		visible = set(frappe.get_list("Additional Salary", filters={"name": ["in", [ph_as.name, outlet_as.name]]}, pluck="name"))
		self.assertEqual(visible, {ph_as.name})
		self.assertTrue(frappe.has_permission("Additional Salary", "read", doc=ph_as))
		self.assertFalse(frappe.has_permission("Additional Salary", "read", doc=outlet_as))
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc(
				{
					"doctype": "Additional Salary",
					"employee": self.outlet_emp.name,
					"company": self.outlet_emp.company,
					"salary_component": self.component,
					"amount": 50000,
					"payroll_date": today(),
				}
			).insert()

		# HR User + Payroll Outlet: sees Outlet only, blocked from reading or creating PH
		frappe.set_user(self.user_hr_outlet)
		visible = set(frappe.get_list("Additional Salary", filters={"name": ["in", [ph_as.name, outlet_as.name]]}, pluck="name"))
		self.assertEqual(visible, {outlet_as.name})
		self.assertTrue(frappe.has_permission("Additional Salary", "read", doc=outlet_as))
		self.assertFalse(frappe.has_permission("Additional Salary", "read", doc=ph_as))
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc(
				{
					"doctype": "Additional Salary",
					"employee": self.ph_emp.name,
					"company": self.ph_emp.company,
					"salary_component": self.component,
					"amount": 50000,
					"payroll_date": today(),
				}
			).insert()

		# Pure HR Manager, Both Payroll roles, and System Manager can read both PH & Outlet docs
		for full_user in (self.user_mgr_pure, self.user_hr_both, self.user_sys_ph):
			with self.subTest(user=full_user):
				frappe.set_user(full_user)
				visible = set(frappe.get_list("Additional Salary", filters={"name": ["in", [ph_as.name, outlet_as.name]]}, pluck="name"))
				self.assertEqual(visible, {ph_as.name, outlet_as.name})
				self.assertTrue(frappe.has_permission("Additional Salary", "read", doc=ph_as))
				self.assertTrue(frappe.has_permission("Additional Salary", "read", doc=outlet_as))

	def test_payroll_entry_list_permission_and_write_enforcement(self):
		ph_pe = frappe.get_doc(
			{
				"doctype": "Payroll Entry",
				"company": self.ph_emp.company,
				"posting_date": today(),
				"payroll_frequency": "Monthly",
				"start_date": "2026-10-01",
				"end_date": "2026-10-31",
				"currency": "IDR",
				"exchange_rate": 1,
				"payroll_payable_account": frappe.db.get_value("Salary Structure Assignment", {"employee": self.ph_emp.name, "docstatus": 1}, "payroll_payable_account"),
				"cost_center": frappe.db.get_value("Company", self.ph_emp.company, "cost_center"),
			}
		).insert(ignore_permissions=True)
		outlet_pe = frappe.get_doc(
			{
				"doctype": "Payroll Entry",
				"company": self.outlet_emp.company,
				"posting_date": today(),
				"payroll_frequency": "Monthly",
				"start_date": "2026-10-01",
				"end_date": "2026-10-31",
				"currency": "IDR",
				"exchange_rate": 1,
				"payroll_payable_account": frappe.db.get_value("Salary Structure Assignment", {"employee": self.outlet_emp.name, "docstatus": 1}, "payroll_payable_account"),
				"cost_center": frappe.db.get_value("Company", self.outlet_emp.company, "cost_center"),
			}
		).insert(ignore_permissions=True)

		frappe.set_user(self.user_mgr_ph)
		self.assertEqual(
			set(frappe.get_list("Payroll Entry", filters={"name": ["in", [ph_pe.name, outlet_pe.name]]}, pluck="name")),
			{ph_pe.name},
		)
		self.assertTrue(frappe.has_permission("Payroll Entry", "read", doc=ph_pe))
		self.assertFalse(frappe.has_permission("Payroll Entry", "read", doc=outlet_pe))
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc(
				{
					"doctype": "Payroll Entry",
					"company": self.outlet_emp.company,
					"posting_date": today(),
					"payroll_frequency": "Monthly",
					"start_date": "2026-11-01",
					"end_date": "2026-11-30",
					"currency": "IDR",
					"exchange_rate": 1,
					"payroll_payable_account": outlet_pe.payroll_payable_account,
					"cost_center": outlet_pe.cost_center,
				}
			).insert()

		frappe.set_user(self.user_hr_outlet)
		self.assertEqual(
			set(frappe.get_list("Payroll Entry", filters={"name": ["in", [ph_pe.name, outlet_pe.name]]}, pluck="name")),
			{outlet_pe.name},
		)
		self.assertTrue(frappe.has_permission("Payroll Entry", "read", doc=outlet_pe))
		self.assertFalse(frappe.has_permission("Payroll Entry", "read", doc=ph_pe))

		for full_user in (self.user_mgr_pure, self.user_hr_both, self.user_sys_ph):
			with self.subTest(user=full_user):
				frappe.set_user(full_user)
				self.assertEqual(
					set(frappe.get_list("Payroll Entry", filters={"name": ["in", [ph_pe.name, outlet_pe.name]]}, pluck="name")),
					{ph_pe.name, outlet_pe.name},
				)
				self.assertTrue(frappe.has_permission("Payroll Entry", "read", doc=ph_pe))
				self.assertTrue(frappe.has_permission("Payroll Entry", "read", doc=outlet_pe))

	def test_full_access_users_can_read_salary_slip_and_salary_structure(self):
		slip = frappe.get_doc(
			{
				"doctype": "Salary Slip",
				"employee": self.outlet_emp.name,
				"company": self.outlet_emp.company,
			}
		)
		ss = frappe.get_doc("Salary Structure", frappe.db.get_value("Salary Structure", {}, "name"))
		for full_user in (self.user_mgr_pure, self.user_hr_both, self.user_sys_ph):
			with self.subTest(user=full_user):
				frappe.set_user(full_user)
				self.assertTrue(frappe.has_permission("Salary Slip", "read", doc=slip))
				self.assertTrue(frappe.has_permission("Salary Structure", "read", doc=ss))

	def test_own_salary_slip_remains_readable_even_when_user_has_other_payroll_scope(self):
		# Link a PH employee to the Outlet payroll user
		frappe.db.set_value("Employee", self.ph_emp.name, "user_id", self.user_hr_outlet)
		own_ph_slip = frappe._dict(employee=self.ph_emp.name, company=self.ph_emp.company)
		# Reading own slip is allowed, writing it is denied
		self.assertTrue(salary_slip_has_permission(own_ph_slip, ptype="read", user=self.user_hr_outlet))
		self.assertFalse(salary_slip_has_permission(own_ph_slip, ptype="write", user=self.user_hr_outlet))

	def test_custom_payroll_apis_respect_ph_and_outlet_scope(self):
		month = "2026-10"
		outlet_companies = set(frappe.get_all("Outlet", pluck="company")) | set(frappe.get_all("Outlet", pluck="name"))

		# Bulk payroll targets & preflight
		frappe.set_user(self.user_mgr_ph)
		ph_targets = get_bulk_targets(month, "create")
		self.assertTrue(all(row.company not in outlet_companies for row in ph_targets))
		ph_preflight = get_preflight(month)
		self.assertTrue(all(row.company not in outlet_companies for row in ph_preflight["missing_ssa"]))

		frappe.set_user(self.user_hr_outlet)
		outlet_targets = get_bulk_targets(month, "create")
		self.assertTrue(all(row.company in outlet_companies for row in outlet_targets))
		outlet_preflight = get_preflight(month)
		self.assertTrue(all(row.company in outlet_companies for row in outlet_preflight["missing_ssa"]))

		# Period input & THR preview + save guard
		frappe.set_user(self.user_hr_ph)
		inp_ph = get_period_input(month)
		self.assertTrue(all(r.company not in outlet_companies for r in inp_ph["rows"]))
		thr_ph = get_thr_preview(month)
		self.assertTrue(all(not r.outlet for r in thr_ph["rows"]))
		with self.assertRaises(frappe.PermissionError):
			save_period_input(month, [{"employee": self.outlet_emp.name, "component": self.component, "amount": 10000}])
		with self.assertRaises(frappe.PermissionError):
			save_thr(month, [{"employee": self.outlet_emp.name, "amount": 100000}])

		frappe.set_user(self.user_mgr_outlet)
		inp_out = get_period_input(month)
		self.assertTrue(all(r.company in outlet_companies for r in inp_out["rows"]))
		thr_out = get_thr_preview(month)
		self.assertTrue(all(bool(r.outlet) for r in thr_out["rows"]))
		with self.assertRaises(frappe.PermissionError):
			save_period_input(month, [{"employee": self.ph_emp.name, "component": self.component, "amount": 10000}])
		with self.assertRaises(frappe.PermissionError):
			save_thr(month, [{"employee": self.ph_emp.name, "amount": 100000}])

	def test_company_and_employee_link_queries_filter_strictly_by_role(self):
		outlet_companies = set(frappe.get_all("Outlet", pluck="company")) | set(frappe.get_all("Outlet", pluck="name"))

		# PH user: dropdown Company has zero outlets; dropdown Employee has zero outlet employees
		frappe.set_user(self.user_mgr_ph)
		ph_cos = {r[0] for r in payroll_company_query("Company", "", "name", 0, 500, {})}
		self.assertIn(self.ph_emp.company, ph_cos)
		self.assertTrue(ph_cos.isdisjoint(outlet_companies))

		ph_emps = [r[0] for r in payroll_employee_query("Employee", "", "name", 0, 100, {})]
		self.assertTrue(ph_emps)
		ph_emp_outlets = frappe.get_all("Employee", filters={"name": ["in", ph_emps]}, pluck="outlet")
		self.assertTrue(all(not o for o in ph_emp_outlets))

		ph_info = get_my_payroll_scope()
		self.assertEqual(ph_info["scope"], SCOPE_PH)

		# Outlet user: dropdown Company has ONLY outlets (PH company excluded); dropdown Employee has ONLY outlet employees
		frappe.set_user(self.user_hr_outlet)
		out_cos = {r[0] for r in payroll_company_query("Company", "", "name", 0, 500, {})}
		self.assertIn(self.outlet_emp.company, out_cos)
		self.assertNotIn(self.ph_emp.company, out_cos)
		self.assertTrue(out_cos.issubset(outlet_companies))

		out_emps = [r[0] for r in payroll_employee_query("Employee", "", "name", 0, 100, {})]
		self.assertTrue(out_emps)
		out_emp_outlets = frappe.get_all("Employee", filters={"name": ["in", out_emps]}, pluck="outlet")
		self.assertTrue(all(bool(o) for o in out_emp_outlets))

		out_info = get_my_payroll_scope()
		self.assertEqual(out_info["scope"], SCOPE_OUTLET)

		# Pure HR Manager sees both
		frappe.set_user(self.user_mgr_pure)
		all_cos = {r[0] for r in payroll_company_query("Company", "", "name", 0, 500, {})}
		self.assertIn(self.ph_emp.company, all_cos)
		self.assertIn(self.outlet_emp.company, all_cos)

	def test_bulk_ssa_and_standard_salary_register_report_do_not_leak(self):
		# Bulk Salary Structure Assignment blocks out-of-scope company & employees
		frappe.set_user(self.user_mgr_ph)
		bulk = frappe.get_doc("Bulk Salary Structure Assignment")
		bulk.company = self.outlet_emp.company
		bulk.from_date = today()
		with self.assertRaises(frappe.PermissionError):
			bulk.get_employees([])
		with self.assertRaises(frappe.PermissionError):
			bulk.bulk_assign_structure([{"employee": self.outlet_emp.name, "base": 1000000, "variable": 0}])

		# Standard HRMS Salary Register report filters out cross-scope rows and blocks cross-scope company filter
		with self.assertRaises(frappe.PermissionError):
			scoped_query_report_run(
				"Salary Register",
				filters={"from_date": "2026-09-01", "to_date": "2026-10-31", "company": self.outlet_emp.company},
			)
		res_ph = scoped_query_report_run(
			"Salary Register",
			filters={"from_date": "2026-09-01", "to_date": "2026-10-31", "company": self.ph_emp.company},
		)
		ph_report_emps = {r.get("employee") for r in (res_ph.get("result") or []) if isinstance(r, dict) and r.get("employee")}
		if ph_report_emps:
			self.assertTrue(all(not o for o in frappe.get_all("Employee", filters={"name": ["in", list(ph_report_emps)]}, pluck="outlet")))

		frappe.set_user(self.user_hr_outlet)
		with self.assertRaises(frappe.PermissionError):
			scoped_query_report_run(
				"Salary Register",
				filters={"from_date": "2026-09-01", "to_date": "2026-10-31", "company": self.ph_emp.company},
			)
		res_out = scoped_query_report_run(
			"Salary Register",
			filters={"from_date": "2026-09-01", "to_date": "2026-10-31", "company": self.outlet_emp.company},
		)
		out_report_emps = {r.get("employee") for r in (res_out.get("result") or []) if isinstance(r, dict) and r.get("employee")}
		if out_report_emps:
			self.assertTrue(all(bool(o) for o in frappe.get_all("Employee", filters={"name": ["in", list(out_report_emps)]}, pluck="outlet")))

	def test_scoped_query_report_run_ignores_caller_user_arg(self):
		from unittest.mock import patch

		frappe.set_user(self.user_mgr_ph)
		with patch("frappe.desk.query_report._run", return_value={"result": []}) as mock_run:
			scoped_query_report_run("Salary Register", filters={"company": self.ph_emp.company}, user="Administrator")
		self.assertNotIn("user", mock_run.call_args.kwargs)

	def test_scoped_export_query_enforces_ph_and_outlet_isolation(self):
		from unittest.mock import patch

		from custom_hr.services.payroll_access import scoped_export_query

		def make_fake_res():
			return {
				"columns": [{"fieldname": "employee", "label": "Employee", "fieldtype": "Link", "options": "Employee"}],
				"result": [{"employee": self.ph_emp.name}, {"employee": self.outlet_emp.name}],
			}

		prev_form_dict = getattr(frappe.local, "form_dict", None)
		try:
			# Cross-scope company filter is rejected immediately on export_query (even with background=1)
			frappe.set_user(self.user_mgr_ph)
			frappe.local.form_dict = frappe._dict(
				report_name="Salary Register",
				file_format_type="CSV",
				filters=frappe.as_json({"from_date": "2026-09-01", "to_date": "2026-10-31", "company": self.outlet_emp.company}),
				export_in_background=1,
			)
			with self.assertRaises(frappe.PermissionError):
				scoped_export_query()

			# Immediate CSV export for PH strips Outlet rows even when company filter is omitted
			frappe.local.form_dict = frappe._dict(
				report_name="Salary Register",
				file_format_type="CSV",
				filters=frappe.as_json({"from_date": "2026-09-01", "to_date": "2026-10-31"}),
				ignore_visible_idx=1,
			)
			with patch("frappe.desk.query_report._run", side_effect=lambda *a, **kw: make_fake_res()):
				scoped_export_query()
			csv_text = frappe.local.response.filecontent.decode("utf-8")
			self.assertIn(self.ph_emp.name, csv_text)
			self.assertNotIn(self.outlet_emp.name, csv_text)

			# Background export via scoped_export_query runs under Outlet user's scope, excluding PH rows
			captured = {}
			frappe.set_user(self.user_hr_outlet)
			frappe.local.form_dict = frappe._dict(
				report_name="Salary Register",
				file_format_type="CSV",
				filters=frappe.as_json({"from_date": "2026-09-01", "to_date": "2026-10-31"}),
				export_in_background=1,
				ignore_visible_idx=1,
			)
			with (
				patch("frappe.desk.query_report._run", side_effect=lambda *a, **kw: make_fake_res()),
				patch("frappe.desk.utils.send_report_email", side_effect=lambda *a, **kw: captured.update(content=a[3])),
			):
				scoped_export_query()
			bg_csv = captured["content"].decode("utf-8")
			self.assertIn(self.outlet_emp.name, bg_csv)
			self.assertNotIn(self.ph_emp.name, bg_csv)
		finally:
			if prev_form_dict is not None:
				frappe.local.form_dict = prev_form_dict
