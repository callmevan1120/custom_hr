"""Unit tests for THR calculation, bulk Additional Salary save, and Excel export."""

import io
import json
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe
from openpyxl import load_workbook

from custom_hr.api import payroll_thr
from custom_hr.api.payroll_thr import calculate_thr_row, export_thr_excel, save_thr


class TestPayrollThr(unittest.TestCase):
	def test_ph_decimal_tenure_prorata_and_full(self):
		desig = {"SPV": {"tunjangan_jabatan": 300000, "tunjangan_resiko": 200000}}
		daily = {"uang_makan": 20000, "transport": 10000}

		# 180 days -> 6.0 months (< 12), PH: 21 * (20k + 10k) + 300k + 200k + 4,000,000 = 5,130,000
		prorata = calculate_thr_row(
			{
				"employee": "EMP-PH-1",
				"employee_name": "Budi",
				"company": "PT Roti Ropi Indonesia",
				"designation": "SPV",
				"salary_structure": "Gaji PH",
				"base": 4000000,
				"date_of_joining": date(2025, 9, 17),
			},
			cutoff_date=date(2026, 3, 16),
			daily_rates=daily,
			designation_allowances=desig,
		)
		self.assertEqual(prorata.category, "PH")
		self.assertEqual(prorata.gaji_pokok, 4000000)
		self.assertEqual(prorata.uang_makan, 420000)
		self.assertEqual(prorata.transport, 210000)
		self.assertEqual(prorata.tunjangan_jabatan, 300000)
		self.assertEqual(prorata.tunjangan_resiko, 200000)
		self.assertEqual(prorata.base_thp, 5130000.0)
		self.assertEqual(prorata.tenure_months, 6.0)
		self.assertTrue(prorata.eligible)
		self.assertEqual(prorata.suggested_thr, 2565000.0)

		# 365 days -> 12.17 months (>= 12), full THR = base_thp
		full = calculate_thr_row(
			{
				"employee": "EMP-PH-2",
				"employee_name": "Siti",
				"company": "PT Roti Ropi Indonesia",
				"designation": "SPV",
				"salary_structure": "Gaji PH",
				"base": 4000000,
				"date_of_joining": date(2025, 3, 16),
			},
			cutoff_date=date(2026, 3, 16),
			daily_rates=daily,
			designation_allowances=desig,
		)
		self.assertEqual(full.tenure_months, 12.17)
		self.assertEqual(full.suggested_thr, 5130000.0)

	def test_outlet_ceiling_and_harian_outlet(self):
		desig = {"Leader": {"tunjangan_jabatan": 250000, "tunjangan_resiko": 150000}}
		daily = {"uang_makan": 15000, "transport": 10000}

		# 95 days -> raw 3.17 -> ceiling 4.0 months; Outlet uses 26 * uang_makan, no transport, no resiko
		outlet = calculate_thr_row(
			{
				"employee": "EMP-OUT-1",
				"employee_name": "Andi",
				"outlet": "Outlet A",
				"designation": "Leader",
				"salary_structure": "Gaji Outlet",
				"base": 3000000,
				"date_of_joining": date(2025, 12, 11),
			},
			cutoff_date=date(2026, 3, 16),
			daily_rates=daily,
			designation_allowances=desig,
		)
		self.assertEqual(outlet.category, "Outlet")
		self.assertEqual(outlet.tenure_months, 4.0)
		self.assertEqual(outlet.uang_makan, 390000)
		self.assertEqual(outlet.transport, 0)
		self.assertEqual(outlet.tunjangan_resiko, 0)
		self.assertEqual(outlet.base_thp, 3640000.0)
		self.assertEqual(outlet.suggested_thr, round((4.0 / 12.0) * 3640000.0))

		# Gaji Harian Outlet: base_thp = base * 26 (+ tunjangan_jabatan), no uang_makan
		harian = calculate_thr_row(
			{
				"employee": "EMP-HAR-1",
				"employee_name": "Dina",
				"outlet": "Outlet B",
				"salary_structure": "Gaji Harian Outlet",
				"base": 100000,
				"date_of_joining": date(2025, 1, 1),
			},
			cutoff_date=date(2026, 3, 16),
			daily_rates=daily,
			designation_allowances=desig,
		)
		self.assertEqual(harian.category, "Harian Outlet")
		self.assertEqual(harian.gaji_pokok, 2600000)
		self.assertEqual(harian.uang_makan, 0)
		self.assertEqual(harian.suggested_thr, 2600000.0)

	def test_missing_future_min_months_and_rounding_override(self):
		no_doj = calculate_thr_row(
			{"employee": "E1", "salary_structure": "Gaji PH", "base": 3000000},
			cutoff_date="2026-03-16",
		)
		self.assertTrue(no_doj.missing_doj)
		self.assertFalse(no_doj.eligible)
		self.assertEqual(no_doj.suggested_thr, 0.0)

		future_doj = calculate_thr_row(
			{"employee": "E2", "salary_structure": "Gaji PH", "base": 3000000, "date_of_joining": "2026-04-01"},
			cutoff_date="2026-03-16",
		)
		self.assertFalse(future_doj.eligible)
		self.assertEqual(future_doj.suggested_thr, 0.0)

		# 15 days = 0.5 months; exact mode (< 1 min_months) ineligible, ceiling mode -> 1.0 month eligible
		short_exact = calculate_thr_row(
			{"employee": "E3", "salary_structure": "Gaji PH", "base": 3000000, "date_of_joining": "2026-03-01"},
			cutoff_date="2026-03-16",
			rounding_mode="exact",
			min_months=1.0,
		)
		self.assertFalse(short_exact.eligible)
		self.assertEqual(short_exact.tenure_months, 0.5)
		self.assertEqual(short_exact.suggested_thr, 0.0)

		short_ceil = calculate_thr_row(
			{"employee": "E3", "salary_structure": "Gaji PH", "base": 3000000, "date_of_joining": "2026-03-01"},
			cutoff_date="2026-03-16",
			rounding_mode="ceiling",
			min_months=1.0,
		)
		self.assertTrue(short_ceil.eligible)
		self.assertEqual(short_ceil.tenure_months, 1.0)
		self.assertEqual(short_ceil.suggested_thr, 250000.0)

	def test_save_thr_plans_creates_replaces_cancels_and_validates(self):
		existing_cells = {
			("EMP-2", "THR"): [SimpleNamespace(name="ADS-2", amount=500000)],
			("EMP-3", "THR"): [SimpleNamespace(name="ADS-3", amount=600000)],
			("EMP-4", "THR"): [SimpleNamespace(name="ADS-4", amount=700000)],
		}
		inserted_docs = []
		cancelled_names = []

		def fake_get_doc(arg1, arg2=None):
			if isinstance(arg1, dict):
				doc = MagicMock()
				doc.payload = arg1
				doc.submit.side_effect = lambda: inserted_docs.append(arg1)
				return doc
			doc = MagicMock()
			doc.cancel.side_effect = lambda: cancelled_names.append(arg2)
			return doc

		changes = json.dumps(
			[
				{"employee": "EMP-1", "amount": 1000000},  # create
				{"employee": "EMP-2", "amount": 750000},   # replace
				{"employee": "EMP-3", "amount": 0},        # cancel
				{"employee": "EMP-4", "amount": 700000},   # keep
			]
		)

		order = []
		with (
			patch.object(payroll_thr, "require_page_access"),
			patch("frappe.has_permission", return_value=True),
			patch("frappe.db.exists", return_value="THR"),
			patch.object(payroll_thr, "_lock_employees", side_effect=lambda emps: order.append(("lock", emps))),
			patch.object(
				payroll_thr,
				"_additional_salaries",
				side_effect=lambda *a, **kw: (order.append(("read", a[0])), existing_cells)[1],
			),
			patch.object(payroll_thr, "_paid_employees", return_value=set()),
			patch(
				"frappe.get_all",
				return_value=[
					("EMP-1", "PT A"),
					("EMP-2", "PT A"),
					("EMP-3", "PT A"),
					("EMP-4", "PT A"),
				],
			),
			patch("frappe.get_doc", side_effect=fake_get_doc),
			patch.object(payroll_thr, "_recalculate_draft_slips", return_value=2) as recalc,
		):
			result = save_thr("2026-03", changes)

		self.assertEqual(
			order,
			[("lock", ["EMP-1", "EMP-2", "EMP-3", "EMP-4"]), ("read", ["EMP-1", "EMP-2", "EMP-3", "EMP-4"])],
		)
		self.assertEqual(result, {"create": 1, "replace": 1, "cancel": 1, "keep": 1, "recalculated": 2})
		recalc.assert_called_once_with(
			{"EMP-1", "EMP-2", "EMP-3"}, date(2026, 2, 26), date(2026, 3, 25), {"ADS-2", "ADS-3"}
		)
		self.assertEqual(cancelled_names, ["ADS-2", "ADS-3"])
		self.assertEqual(
			[(d["employee"], d["amount"], str(d["payroll_date"])) for d in inserted_docs],
			[("EMP-1", 1000000.0, "2026-03-25"), ("EMP-2", 750000.0, "2026-03-25")],
		)

		# Negative amount, duplicate employee & submitted slip guard
		with (
			patch.object(payroll_thr, "require_page_access"),
			patch("frappe.has_permission", return_value=True),
			patch("frappe.db.exists", return_value="THR"),
			patch.object(payroll_thr, "_lock_employees") as lock_fn,
			patch.object(payroll_thr, "_additional_salaries", return_value={}),
			patch.object(payroll_thr, "_paid_employees", return_value={"EMP-PAID"}),
			patch("frappe.get_all", return_value=[("EMP-1", "PT A"), ("EMP-PAID", "PT A")]),
			patch("frappe.throw", side_effect=frappe.ValidationError),
		):
			with self.assertRaises(frappe.ValidationError):
				save_thr("2026-03", [{"employee": "EMP-1", "amount": 100000}, {"employee": "EMP-1", "amount": 200000}])
			lock_fn.assert_not_called()
			with self.assertRaises(frappe.ValidationError):
				save_thr("2026-03", [{"employee": "EMP-1", "amount": -10}])
			with self.assertRaises(frappe.ValidationError):
				save_thr("2026-03", [{"employee": "EMP-PAID", "amount": 100000}])

	def test_export_thr_excel_generates_valid_workbook(self):
		sample_preview = {
			"start": "2026-02-26",
			"end": "2026-03-25",
			"cutoff_date": "2026-03-16",
			"component_exists": True,
			"employees": 1,
			"eligible": 1,
			"missing_doj": 0,
			"total_suggested": 2565000.0,
			"total_saved": 2565000.0,
			"rows": [
				frappe._dict(
					employee="EMP-1",
					employee_name="Budi",
					nip="1001",
					company="PT Roti Ropi Indonesia",
					category="PH",
					outlet="",
					department="Finance",
					designation="SPV",
					date_of_joining="2025-09-17",
					tenure_months=6.0,
					gaji_pokok=4000000,
					uang_makan=420000,
					transport=210000,
					tunjangan_jabatan=300000,
					tunjangan_resiko=200000,
					base_thp=5130000.0,
					suggested_thr=2565000.0,
					saved_thr=2565000.0,
					status_note="Prorata (6/12)",
				)
			],
		}

		local_resp = frappe._dict()
		with (
			patch.object(payroll_thr, "require_page_access"),
			patch.object(payroll_thr, "_build_thr_preview", return_value=sample_preview),
			patch("frappe.local", frappe._dict(response=local_resp)),
		):
			export_thr_excel("2026-03", cutoff_date="2026-03-16")

		self.assertEqual(local_resp.filename, "Simulasi_THR_2026-03.xlsx")
		self.assertEqual(local_resp.type, "binary")
		wb = load_workbook(io.BytesIO(local_resp.filecontent))
		ws = wb["Simulasi THR"]
		self.assertEqual(ws["C4"].value, "Budi")
		self.assertEqual(ws["O4"].value, 5130000)
		self.assertEqual(ws["P4"].value, 2565000)
		self.assertEqual(ws["Q4"].value, 2565000)

	def test_period_employees_filters_only_latest_ssa_so_transferred_employees_do_not_duplicate(self):
		captured = {}

		def fake_sql(query, params, as_dict=True):
			captured["query"] = query
			captured["params"] = params
			return []

		with patch("frappe.db.sql", side_effect=fake_sql):
			payroll_thr._period_employees(date(2026, 2, 26), date(2026, 3, 25), company="PT Old")

		self.assertIn("NOT EXISTS", captured["query"])
		self.assertIn("newer.employee = ssa.employee", captured["query"])
		self.assertEqual(captured["params"]["company"], "PT Old")
