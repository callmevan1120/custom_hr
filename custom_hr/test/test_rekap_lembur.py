"""Tests for Rekap Lembur Outlet and Rekap Lembur PH reports + Excel export."""

from __future__ import annotations

import io
import unittest
from datetime import date

import frappe
from openpyxl import load_workbook

from custom_hr.hrm.report.rekap_lembur_outlet import rekap_lembur_outlet
from custom_hr.hrm.report.rekap_lembur_ph import rekap_lembur_ph
from custom_hr.services import rekap_lembur as svc
from custom_hr.services.payroll_access import (
	ROLE_PAYROLL_OUTLET,
	ROLE_PAYROLL_PH,
	setup_payroll_roles_and_permissions,
)


def _ensure_user(email: str, roles: list[str]) -> str:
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


class TestRekapLembur(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(self._cleanup)
		setup_payroll_roles_and_permissions()

	def _cleanup(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def test_default_cutoff_bounds_handles_month_and_year_boundaries(self):
		self.assertEqual(svc.default_cutoff_bounds("2026-10-15"), (date(2026, 9, 26), date(2026, 10, 25)))
		self.assertEqual(svc.default_cutoff_bounds("2026-10-25"), (date(2026, 9, 26), date(2026, 10, 25)))
		self.assertEqual(svc.default_cutoff_bounds("2026-10-26"), (date(2026, 10, 26), date(2026, 11, 25)))
		self.assertEqual(svc.default_cutoff_bounds("2026-01-10"), (date(2025, 12, 26), date(2026, 1, 25)))
		self.assertEqual(svc.default_cutoff_bounds("2026-12-26"), (date(2026, 12, 26), date(2027, 1, 25)))

	def test_date_range_validation(self):
		with self.assertRaises(frappe.ValidationError):
			rekap_lembur_outlet.execute({"from_date": "2026-10-25", "to_date": "2026-10-01"})
		with self.assertRaises(frappe.ValidationError):
			rekap_lembur_ph.execute({"from_date": "2026-08-01", "to_date": "2026-10-25"})

	def test_outlet_and_ph_reports_match_october_sheets_and_stay_strictly_separated(self):
		# Rekap Lembur PH: NO | NAMA | JABATAN | 26 Sep..25 Okt | TOTAL | REGULER | HOLIDAY | UPAH REGULER | UPAH HOLIDAY | TOTAL UPAH
		ph_cols, ph_data, _, _, ph_summary = rekap_lembur_ph.execute(
			{"from_date": "2026-09-26", "to_date": "2026-10-25"}
		)
		ph_names = [c["fieldname"] for c in ph_cols]
		self.assertEqual(ph_names[:3], ["no", "employee_name", "designation"])
		self.assertEqual(ph_names[3], "d_2026_09_26")
		self.assertEqual(ph_names[32], "d_2026_10_25")
		self.assertEqual(
			ph_names[33:],
			["total_hours", "reguler_hours", "holiday_hours", "upah_reguler", "upah_holiday", "upah_total"],
		)
		sep26 = next(c for c in ph_cols if c["fieldname"] == "d_2026_09_26")
		self.assertEqual(sep26["label"], "26 Sep")
		self.assertNotIn("is_holiday", sep26)

		if ph_data:
			total_row = ph_data[-1]
			emp_rows = ph_data[:-1]
			self.assertTrue(total_row.get("is_total_row"))
			# Every employee in PH report must have empty outlet
			ph_emp_ids = [r["employee"] for r in emp_rows]
			outlets = frappe.get_all("Employee", filters={"name": ["in", ph_emp_ids]}, pluck="outlet", ignore_permissions=True)
			self.assertTrue(all(not (o or "").strip() for o in outlets))
			self.assertAlmostEqual(total_row["total_hours"], sum(r["total_hours"] for r in emp_rows), places=2)
			self.assertAlmostEqual(
				total_row["reguler_hours"] + total_row["holiday_hours"], total_row["total_hours"], places=2
			)
			self.assertAlmostEqual(total_row["upah_total"], sum(r["upah_total"] for r in emp_rows), places=2)
			self.assertTrue(ph_summary)

			hasan = next((r for r in emp_rows if "HASAN BASRI" in (r.get("employee_name") or "").upper()), None)
			if hasan:
				self.assertEqual(hasan["d_2026_09_26"], 1.0)
				self.assertEqual(hasan["d_2026_10_14"], 1.0)
				self.assertEqual(hasan["d_2026_10_15"], 4.0)
				self.assertEqual(hasan["reguler_hours"], 1.0)
				self.assertEqual(hasan["holiday_hours"], 5.0)
				self.assertEqual(hasan["total_hours"], 6.0)
				self.assertEqual(hasan["upah_reguler"], 25000.0)
				self.assertEqual(hasan["upah_holiday"], 93750.0)
				self.assertEqual(hasan["upah_total"], 118750.0)

		# Rekap Lembur Outlet: NO | PENEMPATAN | CREW | 26 Sep..25 Okt | TOTAL | UPAH LEMBUR
		out_cols, out_data, _, _, _ = rekap_lembur_outlet.execute(
			{"from_date": "2026-09-26", "to_date": "2026-10-25"}
		)
		out_names = [c["fieldname"] for c in out_cols]
		self.assertEqual(out_names[:3], ["no", "penempatan", "employee_name"])
		self.assertEqual(out_names[-2:], ["total_hours", "upah_total"])
		if out_data:
			out_emp_rows = out_data[:-1]
			out_emp_ids = [r["employee"] for r in out_emp_rows]
			outlets = frappe.get_all("Employee", filters={"name": ["in", out_emp_ids]}, pluck="outlet", ignore_permissions=True)
			self.assertTrue(all(bool((o or "").strip()) for o in outlets))
			date_fields = [c["fieldname"] for c in out_cols if c.get("is_date_col")]
			for row in out_emp_rows[:15]:
				self.assertAlmostEqual(
					row["total_hours"], sum(row.get(df) or 0.0 for df in date_fields), places=2
				)

	def test_zero_overtime_toggle_and_source_modes(self):
		_, without_zero, _, _, _ = rekap_lembur_ph.execute(
			{"from_date": "2026-10-25", "to_date": "2026-10-25", "tampilkan_tanpa_lembur": 0}
		)
		_, with_zero, _, _, _ = rekap_lembur_ph.execute(
			{"from_date": "2026-10-25", "to_date": "2026-10-25", "tampilkan_tanpa_lembur": 1}
		)
		self.assertGreater(len(with_zero), len(without_zero))
		self.assertTrue(any(r["total_hours"] == 0 for r in with_zero[:-1]))

		for src in (svc.SOURCE_PLANNED, svc.SOURCE_ACTUAL):
			cols, data, _, _, _ = rekap_lembur_outlet.execute(
				{"from_date": "2026-09-26", "to_date": "2026-10-25", "sumber_jam": src}
			)
			self.assertTrue(cols)
			if data:
				self.assertTrue(data[-1].get("is_total_row"))

	def test_role_and_payroll_scope_strictly_separate_outlet_and_ph_reports(self):
		from frappe.desk.query_report import run as run_query_report

		user_ph = _ensure_user("rekap.ot.ph@example.com", [ROLE_PAYROLL_PH])
		user_outlet = _ensure_user("rekap.ot.outlet@example.com", [ROLE_PAYROLL_OUTLET])
		user_emp = _ensure_user("rekap.ot.emp@example.com", ["Employee"])

		# Payroll PH can open Rekap Lembur PH and is blocked from Rekap Lembur Outlet
		frappe.set_user(user_ph)
		res_ph = run_query_report(
			"Rekap Lembur PH",
			filters={"from_date": "2026-09-26", "to_date": "2026-10-25"},
		)
		self.assertTrue(res_ph["columns"])
		with self.assertRaises(frappe.PermissionError):
			run_query_report("Rekap Lembur Outlet", filters={"from_date": "2026-09-26", "to_date": "2026-10-25"})
		with self.assertRaises(frappe.PermissionError):
			svc.export_rekap_lembur_excel(kelompok=svc.GROUP_OUTLET, from_date="2026-09-26", to_date="2026-10-25")

		# Payroll Outlet can open Rekap Lembur Outlet and is blocked from Rekap Lembur PH
		frappe.set_user(user_outlet)
		res_out = run_query_report(
			"Rekap Lembur Outlet",
			filters={"from_date": "2026-09-26", "to_date": "2026-10-25"},
		)
		self.assertTrue(res_out["columns"])
		with self.assertRaises(frappe.PermissionError):
			run_query_report("Rekap Lembur PH", filters={"from_date": "2026-09-26", "to_date": "2026-10-25"})
		with self.assertRaises(frappe.PermissionError):
			svc.export_rekap_lembur_excel(kelompok=svc.GROUP_PH, from_date="2026-09-26", to_date="2026-10-25")

		# Plain Employee is blocked from both
		frappe.set_user(user_emp)
		with self.assertRaises(frappe.PermissionError):
			rekap_lembur_outlet.execute({"from_date": "2026-09-26", "to_date": "2026-10-25"})
		with self.assertRaises(frappe.PermissionError):
			rekap_lembur_ph.execute({"from_date": "2026-09-26", "to_date": "2026-10-25"})

	def test_excel_exports_match_outlet_and_ph_october_sheets(self):
		# Outlet export
		svc.export_rekap_lembur_excel(
			kelompok=svc.GROUP_OUTLET,
			from_date="2026-09-26",
			to_date="2026-10-25",
		)
		self.assertEqual(frappe.local.response.type, "binary")
		self.assertEqual(frappe.local.response.filename, "Rekap_Lembur_Outlet_2026-09-26_2026-10-25.xlsx")

		wb = load_workbook(io.BytesIO(frappe.local.response.filecontent), data_only=False)
		ws = wb.active
		self.assertEqual(ws.title, "LEMBUR OUTLET")
		self.assertEqual(ws["B1"].value, "LEMBUR OUTLET")
		self.assertIn("26 September 2026 sd 25 Oktober 2026", ws["B2"].value)
		self.assertEqual(ws["D3"].value, "SEPTEMBER")
		self.assertEqual(ws["I3"].value, "OKTOBER")
		merged_ranges = {str(rng) for rng in ws.merged_cells.ranges}
		self.assertIn("D3:H3", merged_ranges)
		self.assertIn("I3:AG3", merged_ranges)
		self.assertEqual([ws.cell(4, c).value for c in range(1, 5)], ["NO", "PENEMPATAN", "CREW", 26])
		self.assertEqual(ws["AH4"].value, "TOTAL")
		self.assertEqual(ws["AI4"].value, "UPAH LEMBUR")
		self.assertTrue((ws["D4"].fill.start_color.rgb or "").endswith("E2E8F0"))
		self.assertTrue((ws["AH4"].fill.start_color.rgb or "").endswith("FF9900"))
		self.assertEqual(ws.freeze_panes, "D5")
		if ws.max_row >= 6:
			self.assertEqual(ws["AH5"].value, "=SUM(D5:AG5)")
			self.assertEqual(ws.cell(ws.max_row, 2).value, "TOTAL")
			self.assertEqual(ws.cell(ws.max_row, 34).value, f"=SUM(AH5:AH{ws.max_row - 1})")

		# PH export
		svc.export_rekap_lembur_excel(
			kelompok=svc.GROUP_PH,
			from_date="2026-09-26",
			to_date="2026-10-25",
		)
		self.assertEqual(frappe.local.response.filename, "Rekap_Lembur_PH_2026-09-26_2026-10-25.xlsx")
		ph_wb = load_workbook(io.BytesIO(frappe.local.response.filecontent), data_only=False)
		ph_ws = ph_wb.active
		self.assertEqual(ph_ws.title, "OVERTIME INDIVIDU")
		self.assertEqual([ph_ws.cell(4, c).value for c in range(1, 4)], ["NO", "NAMA", "JABATAN"])
		self.assertEqual(
			[ph_ws.cell(4, c).value for c in range(34, 40)],
			["TOTAL", "REGULER", "HOLIDAY", "UPAH REGULER", "UPAH HOLIDAY", "TOTAL UPAH"],
		)
