import unittest
from datetime import date, datetime
from unittest.mock import patch

import frappe

from custom_hr.services.auto_absence import absent_dates, covered_dates, first_full_day, mark_department_absences

WEEKDAYS = frappe._dict(shift_type="Pagi", enabled=1, days="Senin-Jumat")
NOV_2 = date(2026, 11, 2)  # a Monday


class TestAbsentDates(unittest.TestCase):
	def test_only_scheduled_days_are_absent(self):
		days = absent_dates([WEEKDAYS], NOV_2, date(2026, 11, 8), [], [])
		self.assertEqual(days, [date(2026, 11, d) for d in range(2, 7)])  # Saturday and Sunday have no shift

	def test_holidays_and_covered_days_are_skipped(self):
		days = absent_dates([WEEKDAYS], NOV_2, date(2026, 11, 6), [date(2026, 11, 3)], {date(2026, 11, 4)})
		self.assertEqual(days, [date(2026, 11, 2), date(2026, 11, 5), date(2026, 11, 6)])

	def test_a_disabled_row_schedules_nothing(self):
		self.assertEqual(absent_dates([frappe._dict(WEEKDAYS, enabled=0)], NOV_2, NOV_2, [], []), [])

	def test_mid_day_activation_starts_the_next_day(self):
		self.assertEqual(first_full_day(datetime(2026, 10, 26, 14, 45)), date(2026, 10, 27))
		self.assertEqual(first_full_day(datetime(2026, 10, 26)), date(2026, 10, 26))

	def test_covered_dates_includes_submitted_travel_request_clamped_to_range(self):
		trip = frappe._dict(from_date=date(2026, 11, 1), to_date=date(2026, 11, 4))
		with (
			patch("frappe.get_all", return_value=[]),
			patch("frappe.db.exists", side_effect=lambda dt, name: name == "Travel Request"),
			patch("frappe.db.has_column", return_value=True),
			patch("frappe.db.sql", return_value=[trip]),
		):
			days = covered_dates("EMP-1", date(2026, 11, 2), date(2026, 11, 6))
		self.assertEqual(days, {date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4)})

	def test_covered_dates_includes_legacy_perjalanan_dinas_clamped_to_range(self):
		trip = frappe._dict(from_date=date(2026, 11, 3), to_date=date(2026, 11, 7))
		with (
			patch("frappe.get_all", return_value=[]),
			patch("frappe.db.exists", side_effect=lambda dt, name: name == "Perjalanan Dinas"),
			patch("frappe.db.sql", return_value=[trip]),
		):
			days = covered_dates("EMP-1", date(2026, 11, 2), date(2026, 11, 5))
		self.assertEqual(days, {date(2026, 11, 3), date(2026, 11, 4), date(2026, 11, 5)})

	def test_mark_department_absences_excludes_outlet_employees(self):
		seen_emp_filters = []

		def fake_get_all(doctype, **kwargs):
			if doctype == "Department":
				return [frappe._dict(name="Ops", auto_shift_effective_from=datetime(2026, 11, 1))]
			if doctype == "Outlet Shift":
				return [WEEKDAYS]
			if doctype == "Employee":
				seen_emp_filters.append(kwargs.get("filters"))
				return []
			return []

		with patch("frappe.get_all", side_effect=fake_get_all):
			marked = mark_department_absences(until=date(2026, 11, 6))
		self.assertEqual(marked, 0)
		self.assertEqual(seen_emp_filters, [{"department": "Ops", "status": "Active", "outlet": ["is", "not set"]}])

	def test_mark_department_absences_caps_daily_lookback_and_allows_full_backfill(self):
		scanned_ranges = []

		def fake_get_all(doctype, **kwargs):
			if doctype == "Department":
				return [frappe._dict(name="Ops", auto_shift_effective_from=datetime(2026, 1, 1))]
			if doctype == "Outlet Shift":
				return [WEEKDAYS]
			if doctype == "Employee":
				return [frappe._dict(name="EMP-1", company="PT A", date_of_joining=date(2025, 1, 1), relieving_date=None)]
			return []

		with (
			patch("frappe.get_all", side_effect=fake_get_all),
			patch("custom_hr.services.auto_absence.get_holiday_dates_between_range", return_value=[]),
			patch(
				"custom_hr.services.auto_absence.covered_dates",
				side_effect=lambda emp, start, end: (scanned_ranges.append((start, end)), set())[1],
			),
			patch("custom_hr.services.auto_absence.absent_dates", return_value=[]),
		):
			mark_department_absences(until=date(2026, 12, 28))
			mark_department_absences(until=date(2026, 12, 28), lookback_days=None)
		# Default 30-day lookback caps start to Nov 29; lookback_days=None scans full history from Jan 1.
		self.assertEqual(
			scanned_ranges,
			[(date(2026, 11, 29), date(2026, 12, 28)), (date(2026, 1, 1), date(2026, 12, 28))],
		)
