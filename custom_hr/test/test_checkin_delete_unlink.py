# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Tests that Employee Checkin deletion unlinks read-only backlinks safely while active Attendance still guards it."""

import unittest

import frappe

from custom_hr.services.grooming import GROOMING_STEPS


class TestCheckinDeleteUnlink(unittest.TestCase):
	def tearDown(self):
		frappe.db.rollback()
		frappe.clear_messages()

	def _active_employee(self):
		emp = frappe.get_all("Employee", filters={"status": "Active"}, fields=["name", "company"], limit=1)
		if not emp:
			self.skipTest("Butuh minimal 1 karyawan aktif.")
		return emp[0]

	def _insert_checkin(self, employee, log_type, time_str, **extra):
		doc = frappe.get_doc({
			"doctype": "Employee Checkin",
			"employee": employee,
			"log_type": log_type,
			"time": time_str,
			"skip_auto_attendance": 1,
			**extra,
		})
		doc.flags.ignore_validate = True
		return doc.insert(ignore_permissions=True)

	def test_active_attendance_blocks_delete_until_cancelled_and_unlinks_readonly_refs(self):
		emp = self._active_employee()
		day = "2099-06-15"
		ci_in = self._insert_checkin(emp.name, "IN", f"{day} 08:00:00")
		ci_out = self._insert_checkin(emp.name, "OUT", f"{day} 17:00:00")
		frappe.db.set_value("Employee Checkin", ci_out.name, "paired_checkin", ci_in.name, update_modified=False)

		att = frappe.get_doc({
			"doctype": "Attendance",
			"employee": emp.name,
			"company": emp.company,
			"attendance_date": day,
			"status": "Present",
			"source_checkin": ci_in.name,
			"source_checkout": ci_out.name,
		}).insert(ignore_permissions=True)
		att.submit()

		grooming = frappe.get_doc({
			"doctype": "Grooming Check",
			"employee": emp.name,
			"grooming_date": day,
			"submitted_at": f"{day} 08:01:00",
			"checkin": ci_in.name,
			"photos": [{"step": s["key"], "photo": "/files/test-grooming.jpg"} for s in GROOMING_STEPS],
		}).insert(ignore_permissions=True)

		# Submitted Attendance must still block check-in deletion
		with self.assertRaises(frappe.LinkExistsError):
			frappe.delete_doc("Employee Checkin", ci_in.name, ignore_permissions=True)

		# Cancelling Attendance clears source_checkin/source_checkout automatically
		att.cancel()
		self.assertIsNone(frappe.db.get_value("Attendance", att.name, "source_checkin"))
		self.assertIsNone(frappe.db.get_value("Attendance", att.name, "source_checkout"))

		# Simulate legacy already-cancelled Attendance still pointing to ci_in
		frappe.db.set_value("Attendance", att.name, "source_checkin", ci_in.name, update_modified=False)

		# Deleting ci_in unlinks cancelled Attendance, paired OUT check-in, and Grooming Check
		frappe.delete_doc("Employee Checkin", ci_in.name, ignore_permissions=True)
		self.assertFalse(frappe.db.exists("Employee Checkin", ci_in.name))
		self.assertIsNone(frappe.db.get_value("Attendance", att.name, "source_checkin"))
		self.assertIsNone(frappe.db.get_value("Employee Checkin", ci_out.name, "paired_checkin"))
		self.assertIsNone(frappe.db.get_value("Grooming Check", grooming.name, "checkin"))
