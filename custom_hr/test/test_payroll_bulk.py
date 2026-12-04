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
