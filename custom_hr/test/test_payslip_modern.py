import datetime
import unittest
from unittest.mock import patch

import frappe

from custom_hr.services import payslip_print as svc


class TestPayslipModern(unittest.TestCase):
	def test_terbilang_rupiah_common_and_edge_cases(self):
		self.assertEqual(svc.terbilang_rupiah(0), "# Nol Rupiah #")
		self.assertEqual(svc.terbilang_rupiah(11), "# Sebelas Rupiah #")
		self.assertEqual(svc.terbilang_rupiah(19), "# Sembilan Belas Rupiah #")
		self.assertEqual(svc.terbilang_rupiah(100), "# Seratus Rupiah #")
		self.assertEqual(svc.terbilang_rupiah(1000), "# Seribu Rupiah #")
		self.assertEqual(
			svc.terbilang_rupiah(11_850_000),
			"# Sebelas Juta Delapan Ratus Lima Puluh Ribu Rupiah #",
		)
		self.assertEqual(
			svc.terbilang_rupiah(4_138_000),
			"# Empat Juta Seratus Tiga Puluh Delapan Ribu Rupiah #",
		)

	def test_format_rupiah_and_number_clean(self):
		self.assertEqual(svc.format_rupiah(0), "Rp 0")
		self.assertEqual(svc.format_rupiah(11850000), "Rp 11.850.000")
		self.assertEqual(svc.format_rupiah(12500.5), "Rp 12.500,50")
		self.assertEqual(svc.format_rupiah(-50000), "-Rp 50.000")
		self.assertEqual(svc.format_number_clean(22.0), "22")
		self.assertEqual(svc.format_number_clean(4.5), "4,5")
		self.assertEqual(svc.format_hmm_value(0), "0")
		self.assertEqual(svc.format_hmm_value(4.0), "4")
		self.assertEqual(svc.format_hmm_value(2.3), "2.30")
		self.assertEqual(svc.format_hmm_value(1.05), "1.05")

	def test_overtime_hmm_formatting_and_split_overtime_rows(self):
		settings = frappe._dict(disable_rounded_total=1, pph21_ptkp_map=[])
		emp = frappe._dict(employee_number="1001", department="Produksi", designation="Staff")

		single_ot = frappe._dict(
			name="SS-OT-1",
			employee="EMP-1",
			employee_name="Andi",
			company="PT. JUARA ROTI INDONESIA",
			start_date=datetime.date(2026, 12, 1),
			end_date=datetime.date(2026, 12, 25),
			hari_kerja=22,
			jumlah_hadir=22,
			jam_lembur=2.3,
			gross_pay=3_050_000,
			total_deduction=0,
			net_pay=3_050_000,
			earnings=[
				frappe._dict(salary_component="Gaji Pokok", amount=3_000_000),
				frappe._dict(salary_component="Lembur Reguler", amount=50_000),
			],
			deductions=[],
		)
		split_ot = frappe._dict(
			single_ot,
			earnings=[
				frappe._dict(salary_component="Gaji Pokok", amount=3_000_000),
				frappe._dict(salary_component="Lembur Reguler", amount=30_000),
				frappe._dict(salary_component="Lembur Holiday", amount=20_000),
			],
		)
		with (
			patch.object(frappe.db, "get_value", return_value=emp),
			patch.object(frappe, "get_cached_doc", return_value=settings),
			patch.object(svc, "_company_address_and_contact", return_value=("", "")),
			patch.object(svc, "_logo_for_company", return_value=""),
			patch.object(svc, "_leave_days_count", return_value=0.0),
		):
			ctx_single = svc.payslip_modern_context(single_ot)
			ctx_split = svc.payslip_modern_context(split_ot)

		self.assertEqual(ctx_single.lembur_text, "2.30 Jam")
		self.assertEqual(ctx_single.earnings[1].qty_note, "(2.30 Jam)")
		self.assertEqual(ctx_split.lembur_text, "2.30 Jam")
		self.assertEqual(ctx_split.earnings[1].qty_note, "")
		self.assertEqual(ctx_split.earnings[2].qty_note, "")

	def test_make_qr_data_uri_produces_png_data_uri(self):
		uri = svc.make_qr_data_uri("SLIP:TEST-001|THP:Rp 4.138.000")
		self.assertTrue(uri.startswith("data:image/png;base64,"))
		self.assertGreater(len(uri), 100)
		self.assertEqual(svc.make_qr_data_uri(""), "")

	def test_payslip_modern_context_resolves_employee_bank_ptkp_and_lines(self):
		doc = frappe._dict(
			name="Sal Slip/EMP-1/00001",
			employee="EMP-1",
			employee_name="Budi Santoso",
			company="PT. JUARA ROTI INDONESIA",
			department="IT Jakarta - ROPI",
			designation="Senior Engineer",
			start_date=datetime.date(2026, 12, 1),
			end_date=datetime.date(2026, 12, 31),
			posting_date=datetime.date(2026, 12, 25),
			mode_of_payment="Bank",
			bank_name="Bank Mandiri",
			bank_account_no="1220009876543",
			hari_kerja=22,
			jumlah_hadir=22,
			jam_lembur=4,
			jumlah_alpha=0,
			jumlah_telat=1,
			gross_pay=12_630_000,
			total_deduction=780_000,
			net_pay=11_850_000,
			rounded_total=11_850_000,
			earnings=[
				frappe._dict(salary_component="Gaji Pokok", amount=8_500_000),
				frappe._dict(salary_component="Upah Lembur", amount=300_000),
			],
			deductions=[
				frappe._dict(salary_component="PPh Pasal 21", amount=350_000),
				frappe._dict(salary_component="Terlambat", amount=50_000),
			],
		)
		emp = frappe._dict(
			employee_number="20240811",
			department="IT Jakarta - ROPI",
			designation="Senior Engineer",
			outlet=None,
			marital_status="Single",
			dependents=0,
			salary_mode="Bank",
			bank_name="Bank Mandiri",
			bank_ac_no="1220009876543",
		)
		settings = frappe._dict(
			disable_rounded_total=0,
			pph21_ptkp_map=[frappe._dict(marital_status="Single", dependents=0, ptkp_code="TK/0", ter_category="A")],
		)
		with (
			patch.object(frappe.db, "get_value", return_value=emp),
			patch.object(frappe, "get_cached_doc", return_value=settings),
			patch.object(svc, "_company_address_and_contact", return_value=("Jl. Cokro, Klaten", "Telp: 08123")),
			patch.object(svc, "_logo_for_company", return_value="/private/files/JURI-removebg-preview.png"),
			patch.object(svc, "_leave_days_count", return_value=0.0),
		):
			ctx = svc.payslip_modern_context(doc)

		self.assertEqual(ctx.nip, "20240811")
		self.assertEqual(ctx.ptkp_code, "TK/0")
		self.assertEqual(ctx.payment_mode, "Transfer Bank")
		self.assertEqual(ctx.bank_display, "Bank Mandiri - 1220009876543")
		self.assertEqual(ctx.lokasi, "Jakarta")
		self.assertEqual(ctx.periode_label, "Desember 2026")
		self.assertEqual(ctx.tanggal_cetak_short, "25 Des 2026")
		self.assertEqual(ctx.hari_kerja_text, "22 Hari")
		self.assertEqual(ctx.lembur_text, "4 Jam")
		self.assertEqual(ctx.earnings[1].qty_note, "(4 Jam)")
		self.assertEqual(ctx.deductions[1].qty_note, "(1 Hari)")
		self.assertEqual(ctx.payable_formatted, "Rp 11.850.000")
		self.assertEqual(ctx.terbilang, "# Sebelas Juta Delapan Ratus Lima Puluh Ribu Rupiah #")
		self.assertTrue(ctx.qr_data_uri.startswith("data:image/png;base64,"))

	def test_both_juri_print_formats_exist_and_render(self):
		self.assertTrue(frappe.db.exists("Print Format", "Slip Gaji JURI"))
		self.assertTrue(frappe.db.exists("Print Format", "Slip Gaji JURI Modern"))
		slip_name = frappe.db.get_value("Salary Slip", {"company": "PT. JUARA ROTI INDONESIA"}, "name")
		if slip_name:
			html_old = frappe.get_print("Salary Slip", slip_name, print_format="Slip Gaji JURI", no_letterhead=1)
			html_new = frappe.get_print("Salary Slip", slip_name, print_format="Slip Gaji JURI Modern", no_letterhead=1)
			self.assertIn("PRIBADI &amp; RAHASIA", html_old)
			self.assertIn("SLIP GAJI KARYAWAN", html_new)
			self.assertIn("TOTAL PENERIMAAN BERSIH", html_new)
			self.assertIn("#8A5D3B", html_new)
			self.assertIn("#F9B828", html_new)
