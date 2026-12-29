"""Payroll period input: the 26-25 period and what saving one cell does to its Additional Salary."""

from decimal import Decimal
import unittest
from datetime import date
from unittest.mock import MagicMock, patch

import frappe

from custom_hr.api import payroll_input
from custom_hr.api.payroll_input import (
	_attendance,
	_lock_employees,
	_recalculate_draft_slips,
	period_bounds,
	plan_cell,
	save_period_input,
)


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

	def test_save_period_input_locks_employees_before_reading_and_rejects_duplicate_keys(self):
		# _lock_employees locks sorted deduplicated employee rows via FOR UPDATE
		with patch("frappe.db.sql") as sql:
			_lock_employees(["EMP-2", "EMP-1", "EMP-2"])
		query, params = sql.call_args.args
		self.assertIn("ORDER BY name FOR UPDATE", query)
		self.assertEqual(params, ("EMP-1", "EMP-2"))

		# Duplicate (employee, component) in one request is rejected before any DB write
		with (
			patch.object(payroll_input, "require_page_access"),
			patch.object(payroll_input, "_components", return_value=[frappe._dict(name="Bonus")]),
			patch.object(payroll_input, "_lock_employees") as lock_fn,
			patch("frappe.throw", side_effect=frappe.ValidationError),
		):
			with self.assertRaises(frappe.ValidationError):
				save_period_input(
					"2026-10",
					[
						{"employee": "EMP-1", "component": "Bonus", "amount": 50000},
						{"employee": "EMP-1", "component": "Bonus", "amount": 75000},
					],
				)
		lock_fn.assert_not_called()

		# Normal save acquires employee locks strictly before reading existing Additional Salary rows
		order = []
		created_docs = []

		def fake_doc(payload):
			doc = MagicMock()
			doc.submit.side_effect = lambda: created_docs.append(payload)
			return doc

		with (
			patch.object(payroll_input, "require_page_access"),
			patch.object(payroll_input, "require_employee_payroll_scope"),
			patch.object(payroll_input, "_components", return_value=[frappe._dict(name="Bonus")]),
			patch.object(payroll_input, "_lock_employees", side_effect=lambda emps: order.append(("lock", emps))),
			patch.object(
				payroll_input,
				"_additional_salaries",
				side_effect=lambda *a, **kw: (order.append(("read", a[0])), {})[1],
			),
			patch.object(payroll_input, "_paid_employees", return_value=set()),
			patch("frappe.get_all", return_value=[("EMP-1", "PT A"), ("EMP-2", "PT A")]),
			patch("frappe.get_doc", side_effect=fake_doc),
			patch.object(payroll_input, "_recalculate_draft_slips", return_value=0),
		):
			res = save_period_input(
				"2026-10",
				[
					{"employee": "EMP-2", "component": "Bonus", "amount": 10000},
					{"employee": "EMP-1", "component": "Bonus", "amount": 20000},
				],
			)
		self.assertEqual(order, [("lock", ["EMP-1", "EMP-2"]), ("read", ["EMP-1", "EMP-2"])])
		self.assertEqual(res["create"], 2)
		self.assertEqual(len(created_docs), 2)
