"""Ensure cross-company Salary Structures never overwrite Salary Slip.company."""

import unittest
from unittest.mock import patch

import frappe

from custom_hr.overrides.payroll import CustomSalarySlip, _resolve_slip_company


class TestPayrollSlipCompany(unittest.TestCase):
	def test_resolve_prefers_payroll_entry_then_employee(self):
		def fake_cached(doctype, name, fieldname):
			if doctype == "Payroll Entry" and name == "PE-PKU":
				return "RS PKU MUHAMMADIYAH DELANGGU"
			if doctype == "Employee" and name == "EMP-1":
				return "PT OUTLET B"
			return None

		with patch("frappe.get_cached_value", side_effect=fake_cached):
			self.assertEqual(
				_resolve_slip_company(frappe._dict(payroll_entry="PE-PKU", employee="EMP-1")),
				"RS PKU MUHAMMADIYAH DELANGGU",
			)
			self.assertEqual(
				_resolve_slip_company(frappe._dict(employee="EMP-1")),
				"PT OUTLET B",
			)
			self.assertIsNone(_resolve_slip_company(frappe._dict(company="PT X")))

	def test_process_salary_structure_restores_employee_or_pe_company(self):
		slip = CustomSalarySlip.__new__(CustomSalarySlip)
		slip.doctype = "Salary Slip"
		slip.name = "Preview"
		slip.employee = "EMP-1"
		slip.payroll_entry = None
		# Simulate get_mapped_doc having copied PT. JUARA ROTI INDONESIA from Salary Structure
		slip.company = "PT. JUARA ROTI INDONESIA"
		slip.letter_head = "JURI LH"

		def fake_cached(doctype, name, fieldname):
			if doctype == "Employee" and name == "EMP-1" and fieldname == "company":
				return "RS PKU MUHAMMADIYAH DELANGGU"
			if doctype == "Company" and name == "RS PKU MUHAMMADIYAH DELANGGU" and fieldname == "default_letter_head":
				return "PKU LH"
			return None

		with (
			patch("frappe.get_cached_value", side_effect=fake_cached),
			patch("hrms.payroll.doctype.salary_slip.salary_slip.SalarySlip.process_salary_structure") as parent_proc,
		):
			slip.process_salary_structure(for_preview=1)

		parent_proc.assert_called_once_with(for_preview=1, lwp_days_corrected=None)
		self.assertEqual(slip.company, "RS PKU MUHAMMADIYAH DELANGGU")
		self.assertEqual(slip.letter_head, "PKU LH")

	def test_get_emp_and_working_day_details_preserves_existing_company_and_letter_head(self):
		slip = CustomSalarySlip.__new__(CustomSalarySlip)
		slip.doctype = "Salary Slip"
		slip.name = "Sal Slip/EMP-1/00001"
		slip.employee = "EMP-1"
		slip.payroll_entry = "PE-PKU"
		slip.company = "RS PKU MUHAMMADIYAH DELANGGU"
		slip.letter_head = None

		def fake_get_details(self_doc):
			# Simulate make_salary_slip overwriting company & letter_head from Salary Structure
			self_doc.company = "PT. JUARA ROTI INDONESIA"
			self_doc.letter_head = "JURI LH"
			self_doc.process_salary_structure()

		with (
			patch("frappe.get_cached_value", return_value="RS PKU MUHAMMADIYAH DELANGGU"),
			patch(
				"hrms.payroll.doctype.salary_slip.salary_slip.SalarySlip.get_emp_and_working_day_details",
				new=fake_get_details,
			),
			patch("hrms.payroll.doctype.salary_slip.salary_slip.SalarySlip.process_salary_structure"),
		):
			slip.get_emp_and_working_day_details()

		self.assertEqual(slip.company, "RS PKU MUHAMMADIYAH DELANGGU")
		self.assertIsNone(slip.letter_head)
