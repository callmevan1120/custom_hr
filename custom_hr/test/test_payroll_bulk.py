import unittest
from unittest.mock import patch

import frappe

from custom_hr.api import payroll_bulk
from custom_hr.api.payroll_bulk import blocker, get_preflight

KEY = ("Company A", "Hutang Gaji - OA")


class TestPayrollBulkBlocker(unittest.TestCase):
	def test_a_ready_target_has_no_blocker(self):
		self.assertIsNone(blocker(KEY, {("Company A", "Other - OA")}, KEY[1], "Main - OA"))

	def test_each_reason_in_order(self):
		self.assertEqual(blocker(KEY, {KEY}, None, None), "Already created")
		self.assertEqual(blocker(KEY, {KEY: "Queued"}, None, None), "Queued in background")
		self.assertEqual(blocker(KEY, {KEY: "Failed"}, None, None), "Last run failed")
		self.assertEqual(blocker(("Company A", None), set(), None, "Main - OA"), "No payroll payable account on the Salary Structure Assignment")
		self.assertEqual(blocker(KEY, set(), KEY[1], None), "The company has no default Cost Center")

	def test_preflight_reads_company_cost_center_accurately(self):
		def fake_get_all(doctype, **kwargs):
			if doctype == "Account":
				return ["PT A", "PT B"]
			if doctype == "Company":
				return [
					frappe._dict(name="PT A", cost_center="Main - A"),
					frappe._dict(name="PT B", cost_center=None),
				]
			return []

		with (
			patch.object(payroll_bulk, "_require"),
			patch("frappe.db.sql", return_value=[]),
			patch("frappe.db.sql_list", return_value=["PT A", "PT B"]),
			patch("frappe.db.get_single_value", side_effect=lambda dt, field: "2131.002" if "payable" in field else 0),
			patch("frappe.get_all", side_effect=fake_get_all),
		):
			res = get_preflight("2026-10")

		self.assertEqual(
			res["company_issues"],
			[{"company": "PT B", "missing_cost_center": True, "missing_default_payable": False, "default_payable_number": "2131.002"}],
		)

	def test_multi_ssa_uses_only_latest_effective_assignment_in_targets_preflight_and_input(self):
		from datetime import date
		from custom_hr.api.payroll_input import _employees

		pair = frappe.db.sql(
			"""
			SELECT employee, COUNT(*) AS cnt
			FROM `tabSalary Structure Assignment`
			WHERE docstatus = 1
			GROUP BY employee
			HAVING cnt > 1
			LIMIT 1
			""",
			as_dict=True,
		)
		if not pair:
			return
		emp = pair[0].employee
		ssas = frappe.get_all(
			"Salary Structure Assignment",
			filters={"employee": emp, "docstatus": 1},
			fields=["name", "from_date", "creation", "company", "payroll_payable_account"],
			order_by="from_date desc, creation desc, name desc",
		)
		latest, older = ssas[0], ssas[-1]
		end_date = date(2099, 12, 25)
		start_date = date(2099, 11, 26)
		frappe.db.savepoint("test_latest_ssa")
		try:
			# Blank out the historical SSA's payable account while keeping the latest SSA valid.
			frappe.db.set_value("Salary Structure Assignment", older.name, "payroll_payable_account", None, update_modified=False)
			# Ensure latest SSA has a non-empty payable account and employee is Active.
			if not latest.payroll_payable_account:
				frappe.db.set_value("Salary Structure Assignment", latest.name, "payroll_payable_account", "TEST-PAYABLE", update_modified=False)
			frappe.db.set_value("Employee", emp, "status", "Active", update_modified=False)

			preflight = get_preflight("2099-12")
			missing_names = {r.name for r in preflight["missing_payable"]}
			self.assertNotIn(older.name, missing_names)
			self.assertNotIn(latest.name, missing_names)

			rows = _employees(start_date, end_date, search=emp)
			emp_rows = [r for r in rows if r.employee == emp]
			self.assertEqual(len(emp_rows), 1)
			self.assertEqual(emp_rows[0].company, latest.company)

			# Every employee counted in _create_targets must appear at most once across all (company, account) targets.
			targets = payroll_bulk._create_targets(start_date, end_date)
			total_target_emps = sum(t.employees for t in targets)
			total_input_emps = len(_employees(start_date, end_date))
			self.assertEqual(total_target_emps, total_input_emps)
		finally:
			frappe.db.rollback(save_point="test_latest_ssa")
