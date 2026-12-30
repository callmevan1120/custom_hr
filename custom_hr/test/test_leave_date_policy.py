"""Tests for per-Leave-Type backdate & minimum advance-notice (H-) date policy."""

from __future__ import annotations

import base64
import io
import unittest
from datetime import date
from unittest.mock import patch

import frappe
from PIL import Image

from custom_hr.api import leave as leave_api
from custom_hr.overrides.leave_application import CustomLeaveApplication
from custom_hr.services import leave_date_policy as policy_svc


def _tiny_png_b64() -> str:
	buf = io.BytesIO()
	Image.new("RGB", (8, 8), color=(40, 120, 200)).save(buf, format="PNG")
	return base64.b64encode(buf.getvalue()).decode("ascii")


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


class TestLeaveDatePolicyUnit(unittest.TestCase):
	def test_leave_type_validation_rejects_negative_days_and_resets_when_backdate_enabled(self):
		lt_bad = frappe._dict(perbolehkan_backdate=0, min_hari_sebelum=-1)
		with self.assertRaises(frappe.ValidationError):
			policy_svc.validate_leave_type_date_policy(lt_bad)

		lt_backdate = frappe._dict(perbolehkan_backdate=1, min_hari_sebelum=7)
		policy_svc.validate_leave_type_date_policy(lt_backdate)
		self.assertEqual(lt_backdate.min_hari_sebelum, 0)

		lt_valid = frappe._dict(perbolehkan_backdate=0, min_hari_sebelum=7)
		policy_svc.validate_leave_type_date_policy(lt_valid)
		self.assertEqual(lt_valid.min_hari_sebelum, 7)

	def test_min_allowed_from_date_computation(self):
		ref = date(2026, 12, 28)
		self.assertIsNone(policy_svc.min_allowed_from_date({"perbolehkan_backdate": 1, "min_hari_sebelum": 7}, today=ref))
		self.assertEqual(policy_svc.min_allowed_from_date({"perbolehkan_backdate": 0, "min_hari_sebelum": 0}, today=ref), date(2026, 12, 28))
		self.assertEqual(policy_svc.min_allowed_from_date({"perbolehkan_backdate": 0, "min_hari_sebelum": 7}, today=ref), date(2027, 1, 4))

	def _make_leave(self, *, is_new=True, changed=(), docstatus=0, status="Open", leave_type="Izin", from_date="2026-12-28", force=False):
		doc = CustomLeaveApplication.__new__(CustomLeaveApplication)
		doc.doctype = "Leave Application"
		doc.name = None if is_new else "HR-LAP-1"
		doc.docstatus = docstatus
		doc.status = status
		doc.leave_type = leave_type
		doc.from_date = from_date
		doc.to_date = from_date
		doc.flags = frappe._dict(enforce_leave_date_policy=force)
		doc.is_new = lambda: is_new
		doc.has_value_changed = lambda f: f in changed
		return doc

	def test_backdate_blocked_and_min_lead_days_enforced_for_employee(self):
		ref = date(2026, 12, 28)
		with patch.object(policy_svc, "can_bypass_leave_date_policy", return_value=False):
			# 1) perbolehkan_backdate=1 -> yesterday & future both allowed
			with patch.object(
				policy_svc,
				"get_leave_type_date_policy",
				return_value=frappe._dict(perbolehkan_backdate=1, min_hari_sebelum=0),
			):
				policy_svc.validate_leave_application_dates(self._make_leave(leave_type="Sakit", from_date="2026-12-20"), today=ref)

			# 2) perbolehkan_backdate=0, min_hari_sebelum=0 -> yesterday blocked, today allowed
			with patch.object(
				policy_svc,
				"get_leave_type_date_policy",
				return_value=frappe._dict(perbolehkan_backdate=0, min_hari_sebelum=0),
			):
				with self.assertRaisesRegex(frappe.ValidationError, "backdate"):
					policy_svc.validate_leave_application_dates(self._make_leave(from_date="2026-12-27"), today=ref)
				policy_svc.validate_leave_application_dates(self._make_leave(from_date="2026-12-28"), today=ref)

			# 3) perbolehkan_backdate=0, min_hari_sebelum=7 -> H-6 (Jan 3) blocked, H-7 (Jan 4) allowed
			with patch.object(
				policy_svc,
				"get_leave_type_date_policy",
				return_value=frappe._dict(perbolehkan_backdate=0, min_hari_sebelum=7),
			):
				for bad in ("2026-12-27", "2026-12-28", "2027-01-03"):
					with self.subTest(bad=bad), self.assertRaisesRegex(frappe.ValidationError, "7 hari"):
						policy_svc.validate_leave_application_dates(self._make_leave(from_date=bad), today=ref)
				policy_svc.validate_leave_application_dates(self._make_leave(from_date="2027-01-04"), today=ref)
				policy_svc.validate_leave_application_dates(self._make_leave(from_date="2027-01-05"), today=ref)

	def test_existing_request_approval_not_blocked_unless_date_or_type_changes(self):
		ref = date(2027, 1, 2)
		with (
			patch.object(policy_svc, "can_bypass_leave_date_policy", return_value=False),
			patch.object(
				policy_svc,
				"get_leave_type_date_policy",
				return_value=frappe._dict(perbolehkan_backdate=0, min_hari_sebelum=7),
			),
		):
			# Approving an already-filed request (no change to from_date/leave_type) passes on H-2
			existing = self._make_leave(is_new=False, changed=(), from_date="2027-01-04")
			policy_svc.validate_leave_application_dates(existing, today=ref)

			# Editing from_date on a draft to violate H-7 is blocked
			edited = self._make_leave(is_new=False, changed=("from_date",), from_date="2027-01-04")
			with self.assertRaises(frappe.ValidationError):
				policy_svc.validate_leave_application_dates(edited, today=ref)

	def test_hr_bypass_applies_in_desk_but_pwa_flag_always_enforces(self):
		ref = date(2026, 12, 28)
		with (
			patch.object(policy_svc, "can_bypass_leave_date_policy", return_value=True),
			patch.object(
				policy_svc,
				"get_leave_type_date_policy",
				return_value=frappe._dict(perbolehkan_backdate=0, min_hari_sebelum=7),
			),
		):
			# Desk entry by HR Manager bypasses
			policy_svc.validate_leave_application_dates(self._make_leave(from_date="2026-12-27", force=False), today=ref)
			# PWA entry (enforce_leave_date_policy=True) still enforces strictly
			with self.assertRaises(frappe.ValidationError):
				policy_svc.validate_leave_application_dates(self._make_leave(from_date="2026-12-27", force=True), today=ref)

	def test_validate_dates_works_when_hrms_lacks_validate_half_day_date(self):
		doc = self._make_leave(leave_type="Sakit", from_date="2026-12-20")
		doc.half_day = 0
		doc.half_day_date = None
		doc.validate_dates_across_allocation = lambda: None
		doc.validate_back_dated_application = lambda: None
		with (
			patch("custom_hr.overrides.leave_application.get_leave_type_date_policy", return_value=frappe._dict(perbolehkan_backdate=1, min_hari_sebelum=0)),
			patch("custom_hr.overrides.leave_application.is_lwp", return_value=True),
			patch("custom_hr.overrides.leave_application.validate_leave_application_dates"),
		):
			# On hrms v16.61.0 (no validate_half_day_date), valid date passes
			doc.validate_dates()
			# Out-of-range half_day_date is still rejected identically to hrms v16.61.0
			doc.half_day = 1
			doc.half_day_date = "2026-12-25"
			with self.assertRaisesRegex(frappe.ValidationError, "Half Day Date"):
				doc.validate_dates()


class TestLeaveDatePolicyDB(unittest.TestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(self._cleanup)

	def _cleanup(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def test_live_policies_api_and_pwa_enforcement_and_global_backdate_override(self):
		# Create two temporary LWP leave types: Sakit (backdate=1) and Izin Pribadi (backdate=0, H-7)
		lt_sakit = frappe.get_doc(
			{
				"doctype": "Leave Type",
				"leave_type_name": "TEST-Sakit-Backdate",
				"is_lwp": 1,
				"perbolehkan_backdate": 1,
				"min_hari_sebelum": 5,  # must be normalized to 0 on validate
			}
		).insert(ignore_permissions=True)
		self.assertEqual(lt_sakit.min_hari_sebelum, 0)

		lt_izin = frappe.get_doc(
			{
				"doctype": "Leave Type",
				"leave_type_name": "TEST-Izin-H7",
				"is_lwp": 1,
				"perbolehkan_backdate": 0,
				"min_hari_sebelum": 7,
			}
		).insert(ignore_permissions=True)

		res = policy_svc.get_leave_type_date_policies()
		allowed_methods = frappe.allowed_http_methods_for_whitelisted_func.get(
			policy_svc.get_leave_type_date_policies, []
		)
		self.assertIn("GET", allowed_methods)
		self.assertIn("POST", allowed_methods)
		today = frappe.utils.getdate(res["today"])
		self.assertTrue(res["can_bypass_in_desk"])
		self.assertIsNone(res["policies"][lt_sakit.name]["min_date"])
		self.assertEqual(res["policies"][lt_sakit.name]["perbolehkan_backdate"], 1)
		self.assertEqual(
			res["policies"][lt_izin.name]["min_date"],
			str(frappe.utils.add_days(today, 7)),
		)
		self.assertEqual(res["policies"][lt_izin.name]["min_hari_sebelum"], 7)

		# Even when HR Settings.restrict_backdated_leave_application is enabled globally,
		# Sakit (perbolehkan_backdate=1) still succeeds for a regular Employee via PWA API!
		emp = frappe.get_all("Employee", filters={"status": "Active"}, fields=["name", "company"], limit=1)
		if not emp:
			return
		emp_name, company = emp[0].name, emp[0].company
		yesterday = str(frappe.utils.add_days(today, -1))
		h_minus_6 = str(frappe.utils.add_days(today, 6))
		h_minus_7 = str(frappe.utils.add_days(today, 7))

		frappe.db.set_single_value("HR Settings", "restrict_backdated_leave_application", 1)
		frappe.db.set_single_value("HR Settings", "role_allowed_to_create_backdated_leave_application", "HR Manager")

		# Remove any colliding attendance on those dates inside this rolled-back transaction
		frappe.db.sql(
			"DELETE FROM `tabAttendance` WHERE employee = %s AND attendance_date IN (%s, %s, %s)",
			(emp_name, yesterday, h_minus_6, h_minus_7),
		)
		frappe.db.sql(
			"DELETE FROM `tabLeave Application` WHERE employee = %s AND from_date IN (%s, %s, %s)",
			(emp_name, yesterday, h_minus_6, h_minus_7),
		)

		att = [{"filename": "bukti.png", "content": _tiny_png_b64()}]

		# PWA rejects Izin H-6 even when called as Administrator
		with self.assertRaises(frappe.ValidationError):
			leave_api.create_leave_with_attachments(
				{
					"employee": emp_name,
					"company": company,
					"leave_type": lt_izin.name,
					"from_date": h_minus_6,
					"to_date": h_minus_6,
					"description": "Keperluan pribadi mendadak",
				},
				att,
			)

		# PWA accepts Izin on exact H-7
		created_izin = leave_api.create_leave_with_attachments(
			{
				"employee": emp_name,
				"company": company,
				"leave_type": lt_izin.name,
				"from_date": h_minus_7,
				"to_date": h_minus_7,
				"description": "Keperluan keluarga terencana",
			},
			att,
		)
		self.assertTrue(created_izin.get("name"))

		# Sakit with perbolehkan_backdate=1 accepts yesterday even for plain Employee
		emp_user = _ensure_user("leave.policy.emp@example.com", ["Employee", "Employee Self Service"])
		frappe.set_user(emp_user)
		self.assertFalse(policy_svc.get_leave_type_date_policies()["can_bypass_in_desk"])
		# Validate dates directly on CustomLeaveApplication for yesterday Sakit
		sakit_doc = frappe.get_doc(
			{
				"doctype": "Leave Application",
				"employee": emp_name,
				"company": company,
				"leave_type": lt_sakit.name,
				"from_date": yesterday,
				"to_date": yesterday,
				"description": "Demam tinggi",
			}
		)
		sakit_doc.validate_dates()
