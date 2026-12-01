"""HR Settings toggle controls whether the mobile app displays leave balances."""

import unittest
from unittest.mock import patch

import frappe

import custom_hr.api as api


class TestLeaveBalanceToggle(unittest.TestCase):
	def test_get_hr_settings_defaults_leave_balance_visibility_to_hidden(self):
		with patch.object(api.frappe.db, "get_singles_dict", return_value=frappe._dict()):
			res = api.get_hr_settings()
		self.assertEqual(res.show_leave_balance_in_mobile_app, 0)

	def test_get_hr_settings_reflects_enabled_toggle(self):
		with patch.object(
			api.frappe.db,
			"get_singles_dict",
			return_value=frappe._dict(show_leave_balance_in_mobile_app="1"),
		):
			res = api.get_hr_settings()
		self.assertEqual(res.show_leave_balance_in_mobile_app, 1)

	def test_hr_settings_custom_field_exists_after_migrate(self):
		meta = frappe.get_meta("HR Settings")
		field = meta.get_field("show_leave_balance_in_mobile_app")
		self.assertIsNotNone(field)
		self.assertEqual(field.fieldtype, "Check")
		self.assertEqual(str(field.default), "0")


if __name__ == "__main__":
	unittest.main()
