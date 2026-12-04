"""Leave Type auto allocation: period maths, validation and the allocation job (rolled back by the runner)."""

import unittest
from datetime import date
from unittest.mock import patch

import frappe

from custom_hr.services.leave_auto_allocation import (
	allocate,
	eligible_from_date,
	period_for,
	period_for_joining,
	validate_leave_type,
)

TYPE = "_Test Auto Izin Sakit"


class TestPeriodFor(unittest.TestCase):
	def test_monthly_from_the_first(self):
		self.assertEqual(period_for("2026-10-30", "Monthly", 1), (date(2026, 10, 1), date(2026, 10, 31)))
		self.assertEqual(period_for("2026-02-01", "Monthly", 1), (date(2026, 2, 1), date(2026, 2, 28)))

	def test_monthly_cutoff_crosses_months_and_years(self):
		self.assertEqual(period_for("2026-10-21", "Monthly", 21), (date(2026, 10, 21), date(2026, 11, 20)))
		self.assertEqual(period_for("2026-10-20", "Monthly", 21), (date(2026, 9, 21), date(2026, 10, 20)))
		self.assertEqual(period_for("2027-01-05", "Monthly", 21), (date(2026, 12, 21), date(2027, 1, 20)))

	def test_quarterly_and_yearly_align_to_january(self):
		self.assertEqual(period_for("2026-11-15", "Quarterly", 1), (date(2026, 10, 1), date(2026, 12, 31)))
		self.assertEqual(period_for("2026-01-10", "Quarterly", 21), (date(2025, 10, 21), date(2026, 1, 20)))
		self.assertEqual(period_for("2026-06-30", "Yearly", 1), (date(2026, 1, 1), date(2026, 12, 31)))


class TestPeriodForJoining(unittest.TestCase):
	def test_yearly_follows_employee_anniversary(self):
		self.assertIsNone(period_for_joining("2025-03-14", "Yearly", "2025-03-15"))
		self.assertEqual(period_for_joining("2025-03-15", "Yearly", "2025-03-15"), (date(2025, 3, 15), date(2026, 3, 14)))
		self.assertEqual(period_for_joining("2026-03-14", "Yearly", "2025-03-15"), (date(2025, 3, 15), date(2026, 3, 14)))
		self.assertEqual(period_for_joining("2026-03-15", "Yearly", "2025-03-15"), (date(2026, 3, 15), date(2027, 3, 14)))

	def test_yearly_leap_day_joiner_has_contiguous_periods(self):
		self.assertEqual(period_for_joining("2025-02-27", "Yearly", "2024-02-29"), (date(2024, 2, 29), date(2025, 2, 27)))
		self.assertEqual(period_for_joining("2025-02-28", "Yearly", "2024-02-29"), (date(2025, 2, 28), date(2026, 2, 27)))
		self.assertEqual(period_for_joining("2028-02-28", "Yearly", "2024-02-29"), (date(2027, 2, 28), date(2028, 2, 28)))
		self.assertEqual(period_for_joining("2028-02-29", "Yearly", "2024-02-29"), (date(2028, 2, 29), date(2029, 2, 27)))

	def test_monthly_month_end_joiner_stays_contiguous(self):
		self.assertEqual(period_for_joining("2026-02-27", "Monthly", "2026-01-31"), (date(2026, 1, 31), date(2026, 2, 27)))
		self.assertEqual(period_for_joining("2026-02-28", "Monthly", "2026-01-31"), (date(2026, 2, 28), date(2026, 3, 30)))
		self.assertEqual(period_for_joining("2026-03-31", "Monthly", "2026-01-31"), (date(2026, 3, 31), date(2026, 4, 29)))

	def test_quarterly_anchored_to_joining_date(self):
		self.assertEqual(period_for_joining("2025-08-09", "Quarterly", "2025-05-10"), (date(2025, 5, 10), date(2025, 8, 9)))
		self.assertEqual(period_for_joining("2025-08-10", "Quarterly", "2025-05-10"), (date(2025, 8, 10), date(2025, 11, 9)))

	def test_eligible_from_date_handles_applicable_after_and_leap_year(self):
		self.assertEqual(eligible_from_date("2025-03-15", 0), date(2025, 3, 15))
		self.assertEqual(eligible_from_date("2026-01-01", 90), date(2026, 4, 1))
		self.assertEqual(eligible_from_date("2025-03-15", 365), date(2026, 3, 15))
		# 2023-03-15 spans leap day 2024-02-29: wait until full 1-year anniversary 2024-03-15
		self.assertEqual(eligible_from_date("2023-03-15", 365), date(2024, 3, 15))
		self.assertEqual(eligible_from_date("2024-02-29", 365), date(2025, 2, 28))


class TestAllocate(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(frappe.db.rollback)
		self.leave_type = frappe.get_doc({
			"doctype": "Leave Type", "leave_type_name": TYPE, "auto_allocate": 1,
			"auto_allocate_every": "Monthly", "auto_allocate_leaves": 2, "auto_allocate_start_day": 1,
		})
		with patch("frappe.enqueue"):
			self.leave_type.insert()
		self.active = frappe.get_all("Employee", filters={"status": "Active", "date_of_joining": ["<=", "2026-10-31"]}, or_filters=[["relieving_date", "is", "not set"], ["relieving_date", ">=", "2026-10-01"]], pluck="name")
		self.assertTrue(self.active, "needs at least one active employee on the site")

	def allocations(self):
		return frappe.get_all("Leave Allocation", filters={"leave_type": TYPE, "docstatus": 1}, fields=["employee", "from_date", "to_date", "new_leaves_allocated"])

	def test_every_active_employee_gets_one_period_and_a_rerun_adds_nothing(self):
		created = allocate(today=date(2026, 10, 15), leave_type=TYPE)
		self.assertEqual(sorted(employee for employee, _ in created), sorted(self.active))
		rows = self.allocations()
		self.assertTrue(all((r.from_date, r.to_date, r.new_leaves_allocated) == (date(2026, 10, 1), date(2026, 10, 31), 2) for r in rows))
		self.assertEqual(allocate(today=date(2026, 10, 20), leave_type=TYPE), [])

	def test_next_period_is_a_new_allocation(self):
		allocate(today=date(2026, 10, 15), leave_type=TYPE)
		allocate(today=date(2026, 11, 1), leave_type=TYPE)
		periods = {(r.from_date, r.to_date) for r in self.allocations()}
		self.assertEqual(periods, {(date(2026, 10, 1), date(2026, 10, 31)), (date(2026, 11, 1), date(2026, 11, 30))})

	def test_applies_to_splits_outlet_and_non_outlet_employees(self):
		outlet = {e.name for e in frappe.get_all("Employee", filters={"name": ["in", self.active], "outlet": ["is", "set"]})}
		for applies_to, expected in (("Outlet", outlet), ("Non-Outlet", set(self.active) - outlet)):
			with self.subTest(applies_to):
				frappe.db.delete("Leave Allocation", {"leave_type": TYPE})
				frappe.db.set_value("Leave Type", TYPE, "auto_allocate_for", applies_to)
				self.assertEqual({employee for employee, _ in allocate(today=date(2026, 10, 15), leave_type=TYPE)}, expected)

	def test_date_of_joining_allocates_individual_anniversary_periods_and_defers_applicable_after(self):
		emp = self.active[0]
		frappe.db.set_value("Employee", emp, "date_of_joining", date(2025, 3, 15))
		frappe.db.set_value("Leave Type", TYPE, {
			"auto_allocate_every": "Yearly",
			"auto_allocate_leaves": 12,
			"auto_allocate_based_on": "Date of Joining",
			"applicable_after": 365,
		})

		# One day before 1st anniversary: employee is not eligible yet, so no allocation is created
		allocate(today=date(2026, 3, 14), leave_type=TYPE)
		emp_rows = [r for r in self.allocations() if r.employee == emp]
		self.assertEqual(emp_rows, [])

		# On 1st anniversary: gets 2026-03-15 .. 2027-03-14
		allocate(today=date(2026, 3, 15), leave_type=TYPE)
		emp_rows = [r for r in self.allocations() if r.employee == emp]
		self.assertEqual([(r.from_date, r.to_date, r.new_leaves_allocated) for r in emp_rows], [(date(2026, 3, 15), date(2027, 3, 14), 12.0)])

		# Re-running within the same anniversary year adds nothing
		self.assertNotIn((emp, TYPE), allocate(today=date(2026, 9, 1), leave_type=TYPE))

		# Next anniversary creates a fresh allocation for 2027-03-15 .. 2028-03-14
		allocate(today=date(2027, 3, 15), leave_type=TYPE)
		emp_rows = [r for r in self.allocations() if r.employee == emp]
		self.assertEqual(
			{(r.from_date, r.to_date) for r in emp_rows},
			{(date(2026, 3, 15), date(2027, 3, 14)), (date(2027, 3, 15), date(2028, 3, 14))},
		)

	def test_fixed_day_defers_until_applicable_after_and_starts_on_eligible_date(self):
		emp = self.active[0]
		frappe.db.set_value("Employee", emp, "date_of_joining", date(2025, 6, 10))
		frappe.db.set_value("Leave Type", TYPE, {
			"auto_allocate_every": "Yearly",
			"auto_allocate_leaves": 12,
			"auto_allocate_based_on": "Fixed Day",
			"auto_allocate_start_day": 1,
			"applicable_after": 365,
		})

		allocate(today=date(2026, 6, 9), leave_type=TYPE)
		self.assertEqual([r for r in self.allocations() if r.employee == emp], [])

		allocate(today=date(2026, 6, 10), leave_type=TYPE)
		emp_rows = [r for r in self.allocations() if r.employee == emp]
		self.assertEqual([(r.from_date, r.to_date) for r in emp_rows], [(date(2026, 6, 10), date(2026, 12, 31))])

	def test_disabled_type_is_skipped(self):
		self.leave_type.auto_allocate = 0
		self.leave_type.save()
		self.assertEqual(allocate(today=date(2026, 10, 15), leave_type=TYPE), [])

	def test_invalid_settings_are_rejected(self):
		for changes in (
			{"auto_allocate_leaves": 0},
			{"auto_allocate_start_day": 29},
			{"is_lwp": 1},
			{"auto_allocate_for": "Outlets"},
			{"auto_allocate_based_on": "Birthday"},
		):
			doc = frappe.copy_doc(self.leave_type)
			doc.update(changes)
			with self.subTest(changes), self.assertRaises(frappe.ValidationError):
				validate_leave_type(doc)

	def test_date_of_joining_does_not_require_start_day(self):
		doc = frappe.copy_doc(self.leave_type)
		doc.auto_allocate_based_on = "Date of Joining"
		doc.auto_allocate_start_day = 0
		validate_leave_type(doc)
