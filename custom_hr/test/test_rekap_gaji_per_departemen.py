"""Tests for Rekap Gaji per Departemen cutoff filter and active Ropi component grouping."""

import unittest
from unittest.mock import patch

import frappe

from custom_hr.hrm.report.rekap_gaji_per_departemen import rekap_gaji_per_departemen as report


class TestRekapGajiPerDepartemen(unittest.TestCase):
	def test_uses_end_date_between_and_groups_active_ropi_components(self):
		slips = [
			frappe._dict(name="SS-1", employee="E1", gross_pay=5000000, total_deduction=200000, net_pay=4800000, department="Produksi"),
			frappe._dict(name="SS-2", employee="E2", gross_pay=3000000, total_deduction=100000, net_pay=2900000, department="Produksi"),
		]
		earnings = [
			frappe._dict(parent="SS-1", salary_component="Gaji Pokok", amount=3000000),
			frappe._dict(parent="SS-1", salary_component="Uang Makan", amount=500000),
			frappe._dict(parent="SS-1", salary_component="Tunjangan Jabatan", amount=500000),
			frappe._dict(parent="SS-1", salary_component="Lembur Reguler", amount=300000),
			frappe._dict(parent="SS-1", salary_component="Lembur Holiday", amount=200000),
			frappe._dict(parent="SS-2", salary_component="Harian Proporsional", amount=2500000),
			frappe._dict(parent="SS-2", salary_component="Tunjangan Shift", amount=500000),
		]
		sql_calls = []

		def fake_sql(query, params=None, as_dict=False):
			sql_calls.append((query, params))
			return slips if len(sql_calls) == 1 else earnings

		with (
			patch("frappe.has_permission"),
			patch("custom_hr.services.payroll_access.employee_scope_sql", return_value=""),
			patch("frappe.db.sql", side_effect=fake_sql),
		):
			_cols, rows, *_ = report.execute({"from_date": "2026-10-01", "to_date": "2026-10-31"})

		self.assertIn("ss.end_date BETWEEN %(from_date)s AND %(to_date)s", sql_calls[0][0])
		self.assertNotIn("ss.start_date >=", sql_calls[0][0])
		self.assertEqual(len(rows), 2)  # Produksi + Total
		dept_row = rows[0]
		self.assertEqual(dept_row["department"], "Produksi")
		self.assertEqual(dept_row["employees"], 2)
		self.assertEqual(dept_row["basic"], 5500000.0)
		self.assertEqual(dept_row["tunjangan"], 1500000.0)
		self.assertEqual(dept_row["lembur"], 500000.0)
		self.assertEqual(dept_row["lain_lain"], 500000.0)
		self.assertEqual(
			dept_row["basic"] + dept_row["tunjangan"] + dept_row["lembur"] + dept_row["lain_lain"],
			dept_row["gross"],
		)
		self.assertEqual(dept_row["net"], 7700000.0)
