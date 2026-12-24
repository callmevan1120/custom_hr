"""Unit tests for Rekap BPJS & Pengeluaran Perusahaan Script Report."""

from __future__ import annotations

import unittest

import frappe

from custom_hr.hrm.report.rekap_bpjs import rekap_bpjs as rpt


def _settings(batas_atas=12000000.0):
	return frappe._dict(
		bpjs_rates=[
			frappe._dict(kode="iuran_bpjs_kesehatan", persen=1.0, batas_atas=batas_atas),
			frappe._dict(kode="iuran_bpjs_ketenagakerjaan", persen=2.0, batas_atas=0.0),
		]
	)


class TestRekapBpjsReport(unittest.TestCase):
	def _slip(self, **overrides):
		base = frappe._dict(
			name="SS-BPJS-1",
			employee="HR-EMP-0001",
			employee_name="Ujang Ugi",
			company="PT. JUARA ROTI INDONESIA",
			department="PRODUKSI",
			designation="SPV PRODUKSI",
			start_date="2026-09-26",
			end_date="2026-10-25",
			docstatus=1,
			dasar_bpjs=3376214.0,
			gross_pay=4781000.42,
			total_deduction=101286.42,
			net_pay=4679714.0,
			nip="190011",
			nik="3272050511990901",
			tidak_ikut_bpjs=0,
		)
		base.update(overrides)
		return base

	def test_builds_bpjs_and_company_expenditure_columns(self):
		slips = [self._slip()]
		details = {
			"SS-BPJS-1": {
				"_has_bpjs_row": 1.0,
				"BPJS Kesehatan": 33762.14,
				"BPJS Ketenagakerjaan": 67524.28,
				"BPJS Pendapatan": 101286.42,
			}
		}
		cols, rows = rpt.build_report(slips, details, _settings(), filters={})
		fieldnames = [c["fieldname"] for c in cols]
		self.assertEqual(
			fieldnames[-7:],
			[
				"total_gaji_bpjs",
				"pengeluaran_perusahaan",
				"bpjs_kes_perusahaan",
				"bpjs_tk_jht",
				"bpjs_tk_jkk",
				"bpjs_tk_jkm",
				"total_bpjs_perusahaan",
			],
		)
		row = rows[0]
		self.assertEqual(row["bulan"], "Oktober")
		self.assertEqual(row["bpjs_kes_karyawan"], 33762.14)
		self.assertEqual(row["bpjs_tk_karyawan"], 67524.28)
		self.assertEqual(row["total_bpjs_karyawan"], 101286.42)
		self.assertEqual(row["bpjs_kes_perusahaan"], 135048.56)
		self.assertEqual(row["bpjs_tk_jht"], 124919.92)
		self.assertEqual(row["bpjs_tk_jkk"], 30048.30)
		self.assertEqual(row["bpjs_tk_jkm"], 10128.64)
		self.assertEqual(row["total_bpjs_perusahaan"], 300145.42)
		self.assertEqual(row["total_gaji_bpjs"], 4781000.42)
		self.assertEqual(row["pengeluaran_perusahaan"], 5081145.84)

	def test_health_cap_and_non_participant_filtering(self):
		slips = [
			self._slip(name="SS-CAP", dasar_bpjs=15000000.0, gross_pay=16000000.0),
			self._slip(name="SS-OPT-OUT", employee="EMP-2", tidak_ikut_bpjs=1, dasar_bpjs=0.0, gross_pay=3000000.0),
			self._slip(name="SS-OUTLET", employee="EMP-3", dasar_bpjs=1000000.0, gross_pay=1800000.0),
		]
		details = {
			"SS-CAP": {"_has_bpjs_row": 1.0, "BPJS Kesehatan": 120000.0, "BPJS Ketenagakerjaan": 300000.0},
			"SS-OPT-OUT": {},
			"SS-OUTLET": {},
		}
		_cols, only_bpjs = rpt.build_report(slips, details, _settings(12000000.0), filters={"hanya_peserta_bpjs": 1})
		self.assertEqual([r["employee"] for r in only_bpjs], ["HR-EMP-0001"])
		# Kesehatan 4% capped at 12M = 480,000; JHT/JKK/JKM uncapped on 15M
		self.assertEqual(only_bpjs[0]["bpjs_kes_perusahaan"], 480000.0)
		self.assertEqual(only_bpjs[0]["bpjs_tk_jht"], 555000.0)

		_cols, all_slips = rpt.build_report(slips, details, _settings(12000000.0), filters={"hanya_peserta_bpjs": 0})
		self.assertEqual(len(all_slips), 3)
		self.assertEqual(all_slips[1]["total_bpjs_perusahaan"], 0.0)
		self.assertEqual(all_slips[2]["total_bpjs_perusahaan"], 0.0)
		self.assertEqual(all_slips[2]["pengeluaran_perusahaan"], 1800000.0)

	def test_reads_employer_bpjs_rates_from_payroll_settings_when_filter_blank(self):
		settings = _settings()
		settings.pph21_employer_bpjs = [
			frappe._dict(kode="bpjs_kesehatan_perusahaan", persen=4.0, batas_atas=12000000.0),
			frappe._dict(kode="jkk", persen=0.24, batas_atas=0.0),
			frappe._dict(kode="jkm", persen=0.3, batas_atas=0.0),
		]
		slips = [self._slip(dasar_bpjs=5000000.0, gross_pay=5500000.0)]
		details = {"SS-BPJS-1": {"_has_bpjs_row": 1.0, "BPJS Kesehatan": 50000.0, "BPJS Ketenagakerjaan": 100000.0}}

		cols, rows = rpt.build_report(slips, details, settings, filters={})
		jkk_col = next(c for c in cols if c["fieldname"] == "bpjs_tk_jkk")
		self.assertIn("0.24%", jkk_col["label"])
		self.assertEqual(rows[0]["bpjs_tk_jkk"], 12000.0)

		# Explicit filter value still overrides Payroll Settings.
		_cols2, rows_override = rpt.build_report(slips, details, settings, filters={"rate_jkk": 0.89})
		self.assertEqual(rows_override[0]["bpjs_tk_jkk"], 44500.0)
