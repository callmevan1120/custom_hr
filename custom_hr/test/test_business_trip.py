# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Tests for native Travel Request customization, geofence bypass, penalty exemption, and Rekap report."""

import unittest
from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.utils import get_datetime, getdate

from hrms.hr.doctype.employee_checkin.employee_checkin import CheckinRadiusExceededError
from custom_hr.api.checkin import validate_checkin_location
from custom_hr.hrm.report.rekap_perjalanan_dinas.rekap_perjalanan_dinas import execute as execute_rekap
from custom_hr.overrides.employee_checkin import CustomEmployeeCheckin
from custom_hr.overrides.shift_type import CustomShiftType
from custom_hr.services.attendance_duration import fill_durations
from custom_hr.services.business_trip import (
	active_business_trip,
	active_travel_request,
	apply_to_attendance,
	checkin_business_trip,
	stamp_checkin,
)
from custom_hr.services.outlet_attendance import calculate_session_attendance
from custom_hr.services.outlet_geofence import validate_department_geofence, validate_outlet_geofence
from custom_hr.services.test_outlet_attendance import session as make_outlet_session


class TestBusinessTripPure(unittest.TestCase):
	def tearDown(self):
		frappe.clear_messages()

	def test_outlet_geofence_bypass_requires_gps_and_ignores_radius(self):
		doc = frappe.get_doc({
			"doctype": "Employee Checkin",
			"employee": "EMP-TRIP-01",
			"attendance_source": "Outlet",
			"outlet_at_checkin": "Outlet A",
			"time": "2026-11-27 08:00:00",
			"latitude": -6.2000,
			"longitude": 106.8166,
		})
		with (
			patch("custom_hr.services.outlet_geofence.frappe.db.get_single_value", return_value=1),
			patch("custom_hr.services.outlet_geofence.checkin_business_trip", return_value="PD-2026-11-00001"),
		):
			self.assertTrue(validate_outlet_geofence(doc))
			self.assertEqual((doc.latitude, doc.longitude), (-6.2, 106.8166))

			missing_gps = frappe.get_doc({
				"doctype": "Employee Checkin",
				"employee": "EMP-TRIP-01",
				"attendance_source": "Outlet",
				"outlet_at_checkin": "Outlet A",
				"time": "2026-11-27 08:00:00",
				"latitude": 0,
				"longitude": 0,
			})
			with self.assertRaises(frappe.ValidationError):
				validate_outlet_geofence(missing_gps)

	def test_outlet_geofence_still_rejects_outside_radius_without_business_trip(self):
		doc = frappe.get_doc({
			"doctype": "Employee Checkin",
			"employee": "EMP-TRIP-01",
			"attendance_source": "Outlet",
			"outlet_at_checkin": "Outlet A",
			"time": "2026-11-27 08:00:00",
			"latitude": -6.9,
			"longitude": 107.6,
		})
		outlet_loc = frappe._dict(name="Outlet A", shift_location="Loc A", latitude=-7.0, longitude=110.0, checkin_radius=100)
		with (
			patch("custom_hr.services.outlet_geofence.frappe.db.get_single_value", return_value=1),
			patch("custom_hr.services.outlet_geofence.checkin_business_trip", return_value=None),
			patch("custom_hr.services.outlet_geofence.read_outlet_geofence", return_value=outlet_loc),
		):
			with self.assertRaises(CheckinRadiusExceededError):
				validate_outlet_geofence(doc)

	def test_department_geofence_bypass_requires_gps_and_ignores_radius(self):
		doc = frappe.get_doc({
			"doctype": "Employee Checkin",
			"employee": "EMP-TRIP-01",
			"attendance_source": "Department",
			"time": "2026-11-27 08:00:00",
			"latitude": -6.2000,
			"longitude": 106.8166,
		})
		location = frappe._dict(name="Head Office", latitude=-7.0, longitude=110.0, checkin_radius=50)
		with (
			patch("custom_hr.services.outlet_geofence.frappe.db.get_single_value", return_value=1),
			patch("custom_hr.services.outlet_geofence.frappe.db.get_value", return_value="Dept A"),
			patch("custom_hr.services.outlet_geofence._department_locations", return_value=[location]),
			patch("custom_hr.services.outlet_geofence.checkin_business_trip", return_value="HR-TRQ-2026-00001"),
		):
			self.assertTrue(validate_department_geofence(doc))
			self.assertEqual((doc.latitude, doc.longitude), (-6.2, 106.8166))

	def test_native_geofence_bypass_requires_gps_and_skips_super_radius(self):
		doc = frappe.get_doc({
			"doctype": "Employee Checkin",
			"employee": "EMP-TRIP-01",
			"time": "2026-11-27 08:00:00",
			"log_type": "IN",
			"latitude": -6.2000,
			"longitude": 106.8166,
		})
		with (
			patch("custom_hr.overrides.employee_checkin.stamp_checkin", return_value="PD-2026-11-00001"),
			patch("custom_hr.overrides.employee_checkin.validate_outlet_geofence", return_value=False),
			patch("custom_hr.overrides.employee_checkin.validate_department_geofence", return_value=False),
			patch("custom_hr.overrides.employee_checkin.checkin_business_trip", return_value="PD-2026-11-00001"),
			patch("custom_hr.overrides.employee_checkin.cint", return_value=1),
			patch("custom_hr.overrides.employee_checkin.frappe.db.get_single_value", return_value=1),
		):
			CustomEmployeeCheckin.validate_distance_from_shift_location(doc)
			self.assertEqual((doc.latitude, doc.longitude), (-6.2, 106.8166))

			doc.latitude = 0
			doc.longitude = 0
			with self.assertRaises(frappe.ValidationError):
				CustomEmployeeCheckin.validate_distance_from_shift_location(doc)

	def test_preflight_location_bypasses_native_radius_on_business_trip(self):
		ctx = {
			"employee": "EMP-TRIP-01",
			"server_time": "2026-11-27 08:00:00",
			"outlet": None,
			"mode": "Native",
			"next_action": "IN",
			"allowed": True,
			"paired_checkin": None,
			"shift_work_date": "2026-11-27",
		}
		with (
			patch("custom_hr.api.checkin.get_checkin_context", return_value=ctx),
			patch("custom_hr.api.checkin.frappe.db.get_single_value", return_value=1),
			patch("custom_hr.services.outlet_geofence.validate_outlet_geofence", return_value=False),
			patch("custom_hr.services.outlet_geofence.validate_department_geofence", return_value=False),
			patch("hrms.hr.doctype.employee_checkin.employee_checkin.EmployeeCheckin.fetch_shift"),
			patch("custom_hr.services.business_trip.checkin_business_trip", return_value="PD-2026-11-00001"),
		):
			self.assertEqual(
				validate_checkin_location(latitude=-6.2, longitude=106.8, log_type="IN"),
				{"valid": True},
			)
			with self.assertRaises(frappe.ValidationError):
				validate_checkin_location(latitude=None, longitude=None, log_type="IN")

	def test_stamp_checkin_never_trusts_client_spoofed_trip_on_new_doc(self):
		doc = frappe._dict(
			employee="EMP-TRIP-01",
			time="2026-11-27 08:00:00",
			travel_request="HR-TRQ-SPOOFED",
			perjalanan_dinas="PD-SPOOFED",
		)
		with (
			patch("custom_hr.services.business_trip.active_travel_request", return_value=None),
			patch("custom_hr.services.business_trip._active_legacy_perjalanan_dinas", return_value=None),
		):
			self.assertIsNone(checkin_business_trip(doc))
			self.assertIsNone(stamp_checkin(doc))
			self.assertIsNone(doc.travel_request)
			self.assertIsNone(doc.perjalanan_dinas)

	def test_outlet_attendance_exempts_late_and_early_on_business_trip(self):
		entry, checkout = make_outlet_session()
		entry.time = str(get_datetime(entry.shift_start) + timedelta(minutes=90))
		checkout.time = str(get_datetime(entry.shift_end) - timedelta(minutes=60))
		expected_hours = round((get_datetime(checkout.time) - get_datetime(entry.time)).total_seconds() / 3600, 2)
		normal = calculate_session_attendance(entry, checkout)
		self.assertEqual((normal.late_entry, normal.early_exit), (1, 1))
		self.assertTrue(normal.late_entry_duration)
		self.assertTrue(normal.early_exit_duration)

		trip = calculate_session_attendance(entry, checkout, travel_request="HR-TRQ-2026-00001")
		self.assertEqual(trip.travel_request, "HR-TRQ-2026-00001")
		self.assertIsNone(trip.perjalanan_dinas)
		self.assertEqual((trip.late_entry, trip.early_exit), (0, 0))
		self.assertEqual((trip.late_entry_duration, trip.early_exit_duration), ("", ""))
		self.assertEqual(trip.status, "Present")
		self.assertEqual(trip.working_hours, expected_hours)

		legacy = calculate_session_attendance(entry, checkout, business_trip="PD-2026-11-00001")
		self.assertEqual(legacy.perjalanan_dinas, "PD-2026-11-00001")
		self.assertEqual((legacy.late_entry, legacy.early_exit), (0, 0))

	def test_shift_type_get_attendance_exempts_late_and_early_on_business_trip(self):
		shift_doc = frappe.new_doc("Shift Type")
		logs = [
			frappe._dict(
				employee="EMP-TRIP-01",
				time="2026-11-27 09:30:00",
				shift_start="2026-11-27 08:00:00",
				travel_request="HR-TRQ-2026-00001",
			)
		]
		with patch("hrms.hr.doctype.shift_type.shift_type.ShiftType.get_attendance", return_value=("Present", 6.0, True, True, "in", "out")):
			status, hours, late, early, in_time, out_time = CustomShiftType.get_attendance(shift_doc, logs, 0, 4)
		self.assertEqual((status, hours, late, early, in_time, out_time), ("Present", 6.0, False, False, "in", "out"))

	def test_attendance_validate_hook_stamps_and_clears_durations(self):
		doc = frappe._dict(
			employee="EMP-TRIP-01",
			attendance_date="2026-11-27",
			shift="Pagi",
			in_time="2026-11-27 09:30:00",
			out_time="2026-11-27 15:00:00",
			working_hours=5.5,
			late_entry=1,
			early_exit=1,
			late_entry_duration="1 hr 30 min",
			early_exit_duration="1 hr",
		)
		with (
			patch("custom_hr.services.business_trip.active_travel_request", return_value="HR-TRQ-2026-00001"),
			patch("custom_hr.services.attendance_duration.shift_bounds", return_value=(None, None)),
		):
			apply_to_attendance(doc)
			fill_durations(doc)
		self.assertEqual(doc.travel_request, "HR-TRQ-2026-00001")
		self.assertIsNone(doc.get("perjalanan_dinas"))
		self.assertEqual((doc.late_entry, doc.early_exit), (0, 0))
		self.assertEqual((doc.late_entry_duration, doc.early_exit_duration), ("", ""))

		# Historical Perjalanan Dinas read fallback still stamps legacy column and clears penalties.
		legacy_doc = frappe._dict(
			employee="EMP-TRIP-01",
			attendance_date="2026-11-27",
			late_entry=1,
			early_exit=1,
			late_entry_duration="30 min",
			early_exit_duration="15 min",
		)
		with (
			patch("custom_hr.services.business_trip.active_travel_request", return_value=None),
			patch("custom_hr.services.business_trip._active_legacy_perjalanan_dinas", return_value="PD-2026-11-00001"),
		):
			apply_to_attendance(legacy_doc)
		self.assertIsNone(legacy_doc.get("travel_request"))
		self.assertEqual(legacy_doc.perjalanan_dinas, "PD-2026-11-00001")
		self.assertEqual((legacy_doc.late_entry, legacy_doc.early_exit), (0, 0))


class TestBusinessTripIntegration(unittest.TestCase):
	def setUp(self):
		self.created = []

	def tearDown(self):
		frappe.db.rollback()
		frappe.clear_messages()

	def _active_employees(self, count=2):
		companies = frappe.get_all("Employee", filters={"status": "Active"}, fields=["name", "company", "employee_name"], limit=50)
		by_company = {}
		for row in companies:
			by_company.setdefault(row.company, []).append(row)
		for company, rows in by_company.items():
			if len(rows) >= count:
				return company, rows[:count]
		self.skipTest("Butuh minimal 2 karyawan aktif pada satu company untuk uji integrasi Perjalanan Dinas.")

	def test_travel_request_validation_lookup_and_report(self):
		company, emps = self._active_employees(2)
		# Invalid range rejected
		bad_dates = frappe.get_doc({
			"doctype": "Travel Request",
			"employee": emps[0].name,
			"company": company,
			"from_date": "2099-05-10",
			"to_date": "2099-05-08",
			"destination": "Surabaya",
			"description": "Audit cabang",
		})
		with self.assertRaises(frappe.ValidationError):
			bad_dates.insert(ignore_permissions=True)

		# Duplicate employee (same as primary employee) rejected
		dup_primary = frappe.get_doc({
			"doctype": "Travel Request",
			"employee": emps[0].name,
			"company": company,
			"from_date": "2099-05-10",
			"to_date": "2099-05-12",
			"destination": "Surabaya",
			"description": "Audit cabang",
			"additional_employees": [{"employee": emps[0].name}],
		})
		with self.assertRaises(frappe.ValidationError):
			dup_primary.insert(ignore_permissions=True)

		# Duplicate employee inside additional_employees rejected
		dup_extra = frappe.get_doc({
			"doctype": "Travel Request",
			"employee": emps[0].name,
			"company": company,
			"from_date": "2099-05-10",
			"to_date": "2099-05-12",
			"destination": "Surabaya",
			"description": "Audit cabang",
			"additional_employees": [{"employee": emps[1].name}, {"employee": emps[1].name}],
		})
		with self.assertRaises(frappe.ValidationError):
			dup_extra.insert(ignore_permissions=True)

		# Valid group Travel Request draft defaults travel_type and does NOT activate lookup yet
		trip = frappe.get_doc({
			"doctype": "Travel Request",
			"employee": emps[0].name,
			"company": company,
			"from_date": "2099-05-10",
			"to_date": "2099-05-12",
			"destination": "Surabaya",
			"description": "Audit cabang",
			"additional_employees": [{"employee": emps[1].name}],
		}).insert(ignore_permissions=True)
		self.assertEqual(trip.travel_type, "Domestic")
		self.assertEqual(trip.total_days, 3)
		self.assertIsNone(active_travel_request(emps[0].name, "2099-05-10"))
		self.assertIsNone(active_business_trip(emps[1].name, "2099-05-10"))

		# Submit activates range for both primary and additional employees
		trip.submit()
		self.assertEqual(active_travel_request(emps[0].name, "2099-05-10"), trip.name)
		self.assertEqual(active_business_trip(emps[1].name, "2099-05-12"), trip.name)
		self.assertIsNone(active_business_trip(emps[0].name, "2099-05-09"))
		self.assertIsNone(active_business_trip(emps[0].name, "2099-05-13"))

		# Overlapping submitted Travel Request rejected (primary conflicting with additional_employees)
		overlap = frappe.get_doc({
			"doctype": "Travel Request",
			"employee": emps[1].name,
			"company": company,
			"from_date": "2099-05-12",
			"to_date": "2099-05-14",
			"destination": "Malang",
			"description": "Follow up",
		})
		with self.assertRaises(frappe.ValidationError):
			overlap.insert(ignore_permissions=True)

		# Script Report returns both employees (primary + additional) and summary
		cols, rows, _, _, summary = execute_rekap({
			"company": company,
			"from_date": "2099-05-01",
			"to_date": "2099-05-31",
			"travel_request": trip.name,
		})
		self.assertTrue(cols)
		self.assertEqual(cols[0]["fieldname"], "travel_request")
		self.assertEqual(len(rows), 2)
		self.assertEqual({r.employee for r in rows}, {emps[0].name, emps[1].name})
		self.assertEqual(rows[0].travel_request, trip.name)
		self.assertEqual(rows[0].destination, "Surabaya")
		self.assertEqual(rows[0].purpose, "Audit cabang")
		self.assertEqual(rows[0].total_days, 3)
		self.assertEqual(summary[0]["value"], 1)
		self.assertEqual(summary[1]["value"], 2)
		self.assertEqual(summary[2]["value"], 6)

		# Cancel deactivates lookup for both employees
		trip.cancel()
		self.assertIsNone(active_business_trip(emps[0].name, "2099-05-10"))
		self.assertIsNone(active_business_trip(emps[1].name, "2099-05-10"))

	def test_travel_request_cancel_and_delete_unlink_attendance_and_checkin(self):
		company, emps = self._active_employees(1)
		emp = emps[0]
		trip = frappe.get_doc({
			"doctype": "Travel Request",
			"employee": emp.name,
			"company": company,
			"from_date": "2099-05-20",
			"to_date": "2099-05-20",
			"destination": "Bandung",
			"description": "Kunjungan",
		}).insert(ignore_permissions=True)
		trip.submit()

		checkin = frappe.get_doc({
			"doctype": "Employee Checkin",
			"employee": emp.name,
			"log_type": "IN",
			"time": "2099-05-20 08:00:00",
			"skip_auto_attendance": 1,
			"latitude": -6.2,
			"longitude": 106.8,
		})
		checkin.flags.ignore_validate = True
		checkin.travel_request = trip.name
		checkin.insert(ignore_permissions=True)

		att = frappe.get_doc({
			"doctype": "Attendance",
			"employee": emp.name,
			"company": company,
			"attendance_date": "2099-05-20",
			"status": "Present",
		}).insert(ignore_permissions=True)
		att.submit()
		self.assertEqual(frappe.db.get_value("Attendance", att.name, "travel_request"), trip.name)

		# Cancel must NOT cascade-cancel Attendance and must clear read-only links on both Attendance & Checkin
		trip.reload()
		trip.cancel()
		self.assertEqual(trip.docstatus, 2)
		self.assertEqual(frappe.db.get_value("Attendance", att.name, "docstatus"), 1)
		self.assertIsNone(frappe.db.get_value("Attendance", att.name, "travel_request"))
		self.assertIsNone(frappe.db.get_value("Employee Checkin", checkin.name, "travel_request"))

		# Re-stamp link on cancelled doc edge case and verify delete also unlinks cleanly
		frappe.db.set_value("Employee Checkin", checkin.name, "travel_request", trip.name, update_modified=False)
		frappe.delete_doc("Travel Request", trip.name, ignore_permissions=True)
		self.assertFalse(frappe.db.exists("Travel Request", trip.name))
		self.assertIsNone(frappe.db.get_value("Employee Checkin", checkin.name, "travel_request"))

	def test_legacy_perjalanan_dinas_read_fallback_still_works(self):
		company, emps = self._active_employees(1)
		emp = emps[0]
		legacy = frappe.get_doc({
			"doctype": "Perjalanan Dinas",
			"company": company,
			"from_date": "2099-06-10",
			"to_date": "2099-06-10",
			"destination": "Semarang",
			"purpose": "Historical fallback",
			"employees": [{"employee": emp.name}],
		}).insert(ignore_permissions=True)
		legacy.submit()

		self.assertIsNone(active_travel_request(emp.name, "2099-06-10"))
		self.assertEqual(active_business_trip(emp.name, "2099-06-10"), legacy.name)

		att = frappe.get_doc({
			"doctype": "Attendance",
			"employee": emp.name,
			"company": company,
			"attendance_date": "2099-06-10",
			"status": "Present",
		}).insert(ignore_permissions=True)
		att.submit()
		self.assertIsNone(frappe.db.get_value("Attendance", att.name, "travel_request"))
		self.assertEqual(frappe.db.get_value("Attendance", att.name, "perjalanan_dinas"), legacy.name)
