"""Unit tests for native 1:1 Inter Company Journal Entry payroll payments."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe

from custom_hr.api import payroll_intercompany as ic


class TestPayrollIntercompany(unittest.TestCase):
	def test_resolve_outlet_credit_account_variants(self):
		# Override wins when valid non-group in target company
		with patch("frappe.db.get_value", return_value="2131.099 - Hutang Internal - RPMD") as mock_get:
			self.assertEqual(
				ic.resolve_outlet_credit_account("RS PKU", override_account="2131.099 - Hutang Internal - RPMD"),
				"2131.099 - Hutang Internal - RPMD",
			)
			mock_get.assert_called_once()

		# Strips " - JURI" suffix to match account_name in outlet company
		calls = []

		def fake_get_value(doctype, filters, fieldname=None):
			calls.append(filters)
			if isinstance(filters, dict) and filters.get("account_name") == "Hutang Internal":
				return "2131.005 - Hutang Internal - RPMD"
			return None

		with patch("frappe.db.get_value", side_effect=fake_get_value):
			self.assertEqual(
				ic.resolve_outlet_credit_account("RS PKU", hint="Hutang Internal - JURI"),
				"2131.005 - Hutang Internal - RPMD",
			)

		# Falls back to fallback_number when hint does not match
		def fallback_get_value(doctype, filters, fieldname=None):
			if isinstance(filters, dict) and filters.get("account_number") == "2131.001":
				return "2131.001 - Biaya Yang Akan di Bayar - RPMD"
			return None

		with patch("frappe.db.get_value", side_effect=fallback_get_value), patch("frappe.get_all", return_value=[]):
			self.assertEqual(
				ic.resolve_outlet_credit_account("RS PKU", hint="Hutang Internal - JURI", fallback_number="2131.001"),
				"2131.001 - Biaya Yang Akan di Bayar - RPMD",
			)

	def test_build_outlet_payable_lines_summary_and_employee_wise(self):
		pe = SimpleNamespace(
			doctype="Payroll Entry",
			name="HR-PRUN-1",
			payroll_payable_account="2131.002 - Hutang Gaji - RPMD",
			cost_center="Main - RPMD",
			get_payroll_cost_centers_for_employee=lambda emp, ss: {"CC-A": 50, "CC-B": 50},
		)
		with patch("frappe.get_precision", return_value=2):
			summary = ic._build_outlet_payable_lines(pe, 1500000.0, {}, employee_wise=False)
			self.assertEqual(
				summary,
				[
					{
						"account": "2131.002 - Hutang Gaji - RPMD",
						"debit_in_account_currency": 1500000.0,
						"reference_type": "Payroll Entry",
						"reference_name": "HR-PRUN-1",
						"cost_center": "Main - RPMD",
					}
				],
			)

			emp_wise = ic._build_outlet_payable_lines(
				pe,
				1000001.0,
				{"EMP-1": {"earnings": 1000001.0, "deductions": 0.0, "salary_structure": "Gaji Outlet"}},
				employee_wise=True,
			)
			self.assertEqual(len(emp_wise), 2)
			self.assertEqual(sum(r["debit_in_account_currency"] for r in emp_wise), 1000001.0)
			self.assertTrue(all(r["party_type"] == "Employee" and r["party"] == "EMP-1" for r in emp_wise))

	def test_create_pair_builds_linked_intercompany_jes_and_blocks_duplicates(self):
		pe_doc = SimpleNamespace(
			doctype="Payroll Entry",
			name="HR-PRUN-TEST",
			company="RS PKU MUHAMMADIYAH DELANGGU",
			docstatus=1,
			start_date="2026-09-26",
			end_date="2026-10-25",
			payroll_payable_account="2131.002 - Hutang Gaji - RPMD",
			cost_center="Main - RPMD",
		)

		created = []

		def fake_get_doc(payload):
			doc = MagicMock()
			doc.payload = payload
			doc.name = f"ACC-JV-2026-0000{len(created) + 1}"
			doc.insert.side_effect = lambda: created.append(doc)
			return doc

		def fake_acc_info(doctype, name, fields, as_dict=False):
			if "ROPI" in name or "JURI" in name:
				return frappe._dict(company="PT. JUARA ROTI INDONESIA", is_group=0)
			return frappe._dict(company="RS PKU MUHAMMADIYAH DELANGGU", is_group=0)

		with (
			patch.object(ic, "_existing_payment_jes", return_value={}),
			patch("frappe.db.get_value", side_effect=fake_acc_info),
			patch.object(ic, "_payroll_entry_payable_summary", return_value=(2500000.0, {}, False, 3)),
			patch("frappe.get_precision", return_value=2),
			patch("frappe.get_cached_value", return_value="Main - ROPI"),
			patch("frappe.get_doc", side_effect=fake_get_doc),
			patch("frappe.db.set_value") as mock_set_val,
		):
			res = ic._create_pair(
				pe_doc=pe_doc,
				posting_date="2026-10-25",
				payer_company="PT. JUARA ROTI INDONESIA",
				payer_bank_account="1121.009 - Rekening Bank Out - BCA 0948585262 - JURI",
				payer_receivable_account="1132.003 - Piutang Outlet - ROPI",
				outlet_credit_account="2131.001 - Biaya Yang Akan di Bayar - RPMD",
				batch_ref="IC-PAY-2026-10",
				submit=False,
			)

		self.assertEqual(res["payer_je"], "ACC-JV-2026-00001")
		self.assertEqual(res["outlet_je"], "ACC-JV-2026-00002")
		self.assertEqual(res["docstatus"], 0)
		self.assertEqual(created[0].payload["voucher_type"], "Inter Company Journal Entry")
		self.assertEqual(created[1].payload["voucher_type"], "Inter Company Journal Entry")
		self.assertEqual(created[1].payload["inter_company_journal_entry_reference"], "ACC-JV-2026-00001")
		mock_set_val.assert_called_once_with(
			"Journal Entry", "ACC-JV-2026-00001", "inter_company_journal_entry_reference", "ACC-JV-2026-00002"
		)

		# Duplicate protection rejects a second JE for the same Payroll Entry
		with (
			patch.object(ic, "_existing_payment_jes", return_value={"HR-PRUN-TEST": frappe._dict(journal_entry="ACC-JV-1")}),
			patch("frappe.throw", side_effect=frappe.ValidationError),
			self.assertRaises(frappe.ValidationError),
		):
			ic._create_pair(
				pe_doc=pe_doc,
				posting_date="2026-10-25",
				payer_company="PT. JUARA ROTI INDONESIA",
				payer_bank_account="1121.009 - BCA",
				payer_receivable_account="1132.003 - Piutang",
				outlet_credit_account="2131.001 - Acc",
				batch_ref="IC-PAY-2026-10",
				submit=False,
			)
