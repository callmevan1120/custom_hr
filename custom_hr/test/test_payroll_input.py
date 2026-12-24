"""Payroll period input: the 26-25 period and what saving one cell does to its Additional Salary."""

from decimal import Decimal
import unittest
from datetime import date
from unittest.mock import patch

import frappe

from custom_hr.api.payroll_input import _attendance, _recalculate_draft_slips, period_bounds, plan_cell


class TestPayrollInput(unittest.TestCase):
	def test_period_runs_from_the_26th_to_the_25th(self):
		self.assertEqual(period_bounds("2026-10"), (date(2026, 9, 26), date(2026, 10, 25)))
		self.assertEqual(period_bounds("2026-01"), (date(2025, 12, 26), date(2026, 1, 25)))
		self.assertEqual(period_bounds("2026-03"), (date(2026, 2, 26), date(2026, 3, 25)))
		with patch("frappe.throw", side_effect=frappe.ValidationError), self.assertRaises(frappe.ValidationError):
			period_bounds("")

	def test_a_cell_creates_replaces_cancels_or_keeps(self):
		self.assertEqual(plan_cell([], 50000), "create")
		self.assertEqual(plan_cell([], 0), "keep")
		self.assertEqual(plan_cell([50000], 50000), "keep")
		self.assertEqual(plan_cell([50000], 75000), "replace")
		self.assertEqual(plan_cell([50000], 0), "cancel")
		self.assertEqual(plan_cell([50000], None), "cancel")

	def test_a_cell_with_several_entries_is_never_touched(self):
		self.assertEqual(plan_cell([20000, 30000], 50000), "locked")
		self.assertEqual(plan_cell([20000, 30000], 0), "locked")

	def test_attendance_summary_prorates_half_day_and_includes_dihitung_hadir_leave(self):
		row = frappe._dict(employee="EMP-1", hadir=Decimal("20.43750000"), telat=0, pulang_cepat=0, tidak_out=0)
		with patch("frappe.db.sql", return_value=[row]) as sql:
			result = _attendance(["EMP-1"], date(2026, 9, 26), date(2026, 10, 25))
		query, params = sql.call_args.args[0], sql.call_args.args[1]
		self.assertIn("working_hours", query)
		self.assertIn("missing_checkout", query)
		self.assertIn("half_day_status", query)
		self.assertIn("dihitung_hadir", query)
		self.assertEqual(params["half_day_hours"], 8.0)
		self.assertEqual(result["EMP-1"].hadir, 20.4375)

	def test_recalculate_draft_slips_clears_cancelled_additional_salary_links_and_saves(self):
		saved = []
		slip = frappe._dict(
			earnings=[frappe._dict(additional_salary="ADS-OLD"), frappe._dict(additional_salary="ADS-KEEP")],
			deductions=[frappe._dict(additional_salary="ADS-OLD")],
		)
		slip.set = lambda field, val: slip.__setitem__(field, val)
		slip.save = lambda: saved.append("saved")
		with (
			patch("frappe.get_all", return_value=["SS-DRAFT-1"]),
			patch("frappe.get_doc", return_value=slip),
		):
			count = _recalculate_draft_slips({"EMP-1"}, date(2026, 9, 26), date(2026, 10, 25), {"ADS-OLD"})
		self.assertEqual((count, saved), (1, ["saved"]))
		self.assertEqual([r.additional_salary for r in slip.earnings], ["ADS-KEEP"])
		self.assertEqual(slip.deductions, [])
