# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Employee Checkin overrides.

Adds, without touching the hrms app:
- self-service restrictions (one IN per day, no backdating, check-out window)
- face verification requirement
- pair-scoped outlet attendance and native realtime marking after check-out
- immutable outlet IN snapshots and OUT pairing, with activation still gated
- coordinates are stored even when geolocation tracking is off
"""

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, getdate, now_datetime

from hrms.hr.doctype.employee_checkin.employee_checkin import (
	EmployeeCheckin as BaseEmployeeCheckin,
)

from custom_hr.services.outlet_checkin import (
	_employee_record,
	prepare_or_protect_checkin,
)
from custom_hr.services.outlet_shift import normalize_checkin_datetime
from custom_hr.services.checkin_submission import apply_verified_face
from custom_hr.services.checkout_window import validate_checkout_open
from custom_hr.services.department_shift import apply_department_shift
from custom_hr.services.business_trip import checkin_business_trip, stamp_checkin
from custom_hr.services.outlet_geofence import (
	coordinates,
	device_position,
	require_gps,
	validate_department_geofence,
	validate_outlet_geofence,
)

# users with any of these roles bypass the self-service checkin restrictions
SELF_SERVICE_BYPASS_ROLES = {"HR Manager", "HR User", "System Manager"}
# allowed clock drift between server time and the submitted log time (in seconds)
SELF_CHECKIN_TIME_TOLERANCE_SECONDS = 900


class CustomEmployeeCheckin(BaseEmployeeCheckin):
	def before_validate(self):
		if self.is_new() or not self.get("name"):
			if not (frappe.session.user == "Administrator" or set(frappe.get_roles()) & SELF_SERVICE_BYPASS_ROLES):
				# Device time/flags and face_verified in raw REST payloads are not proof.
				_employee_record(self.employee, for_update=True)
				self.time = now_datetime()
				apply_verified_face(self)
			try:
				self.time = normalize_checkin_datetime(self.time)
			except (ValueError, TypeError, OverflowError, KeyError):
				frappe.throw(_("Waktu absen atau timezone site tidak valid."))
			super().before_validate()
			uses_outlet = prepare_or_protect_checkin(self)
			stamp_checkin(self)
			if uses_outlet:
				# before_validate still runs with ignore_validate: no raw REST,
				# face/ordinary endpoint, or HR flag can skip outlet geofencing.
				self.validate_distance_from_shift_location()
				self.set_geolocation()
			if not uses_outlet and not (frappe.session.user == "Administrator" or set(frappe.get_roles()) & SELF_SERVICE_BYPASS_ROLES):
				self.validate_self_service_time()
				self.validate_daily_checkin_limit()
				self.validate_face_verification()
				self.validate_checkout_window()
		else:
			# Check immutable fields against DB before even normalizing a
			# potentially forged timestamp on an existing locked document.
			prepare_or_protect_checkin(self)
			super().before_validate()

	def validate(self):
		super().validate()
		self.validate_self_service_checkin()

	@frappe.whitelist()
	def fetch_shift(self):
		if not prepare_or_protect_checkin(self) and not apply_department_shift(self):
			return super().fetch_shift()

	def validate_distance_from_shift_location(self):
		if getattr(self, "flags", None) and self.flags.get("from_biometric_device"):
			return
		if self.is_new():
			stamp_checkin(self)
		if not validate_outlet_geofence(self) and not validate_department_geofence(self):
			if checkin_business_trip(self):
				if cint(frappe.db.get_single_value("HR Settings", "allow_geolocation_tracking")) and not (self.get("name") and not self.is_new()):
					lat, lon = device_position(self)
					require_gps(lat, lon)
					self.latitude, self.longitude = lat, lon
				return
			return super().validate_distance_from_shift_location()

	def set_geolocation(self):
		# upstream gates this behind HR Settings; store the payload whenever
		# coordinates are present so the check-in history can show a location
		if self.get("attendance_source") == "Outlet":
			try:
				lat, lon = coordinates(self.latitude, self.longitude)
			except ValueError:
				return  # No fictitious (0, 0) map when optional GPS is absent.
			self.latitude = flt(lat, self.precision("latitude"))
			self.longitude = flt(lon, self.precision("longitude"))
		elif not (self.latitude and self.longitude):
			return

		self.geolocation = frappe.json.dumps(
			{
				"type": "FeatureCollection",
				"features": [
					{
						"type": "Feature",
						"properties": {},
						# geojson needs coordinates in reverse order: long, lat
						"geometry": {"type": "Point", "coordinates": [self.longitude, self.latitude]},
					}
				],
			}
		)

	def validate_self_service_checkin(self):
		"""Restrict employee self-service check-ins:
		- no backdated/future logs (time must be close to server time)
		- face verification required when configured
		- check-out only allowed when there is an open check-in within the allowed window
		"""
		if not self.is_new() or self.flags.get("ignore_checkin_restrictions"):
			return
		if self.get("attendance_source") == "Outlet":
			# Enforced under the employee lock in before_validate/fetch_shift,
			# including when a caller sets flags.ignore_validate.
			return

		if frappe.session.user == "Administrator" or set(frappe.get_roles()) & SELF_SERVICE_BYPASS_ROLES:
			return

		self.validate_self_service_time()
		self.validate_daily_checkin_limit()
		self.validate_face_verification()
		self.validate_checkout_window()

	def validate_daily_checkin_limit(self):
		"""Allow only one check-in per day (and one check-out via the open check-in rule)."""
		if self.log_type != "IN":
			return

		day_start = get_datetime(self.time).replace(hour=0, minute=0, second=0, microsecond=0)
		day_end = day_start + timedelta(days=1)
		log = frappe.qb.DocType("Employee Checkin")
		condition = (
			(log.employee == self.employee) & (log.log_type == "IN")
			& (log.time >= day_start) & (log.time < day_end)
		)
		if self.name:
			condition &= log.name != self.name
		if frappe.qb.from_(log).select(log.name).where(condition).limit(1).for_update().run():
			frappe.throw(
				title=_("Already Checked In"),
				msg=_("You have already checked in today. Please check out instead."),
			)

	def validate_self_service_time(self):
		server_time = now_datetime()
		if (
			self.get("attendance_source") == "Outlet" and self.log_type == "OUT"
			and self.get("checkout_deadline")
			and server_time.replace(microsecond=0) > get_datetime(self.checkout_deadline)
		):
			frappe.throw(_("Batas check-out sesi sudah lewat menurut waktu server. OUT kemarin tidak dapat dicatat dengan mengubah waktu perangkat; hubungi HR untuk koreksi Attendance."))
		drift = abs((get_datetime(self.time) - server_time).total_seconds())
		if drift > SELF_CHECKIN_TIME_TOLERANCE_SECONDS:
			frappe.throw(
				title=_("Invalid Check-in Time"),
				msg=_(
					"You cannot check in or out for a past or future time. "
					"Please raise an Attendance Request to regularize your attendance."
				),
			)

	def validate_face_verification(self):
		if not frappe.db.get_single_value("HR Settings", "require_face_checkin"):
			return

		if not self.face_verified:
			frappe.throw(
				title=_("Face Verification Required"),
				msg=_("Please verify your face in the mobile app to check in or out."),
			)

	def validate_checkout_window(self):
		if self.log_type != "OUT":
			return

		log = frappe.qb.DocType("Employee Checkin")
		condition = log.employee == self.employee
		if self.name:
			condition &= log.name != self.name
		last_log = (
			frappe.qb.from_(log).select(
				log.name, log.employee, log.log_type, log.time,
				log.shift_actual_end, log.shift, log.shift_start, log.shift_end, log.shift_work_date,
			)
			.where(condition).orderby(log.time, log.name, order=frappe.qb.desc)
			.limit(1).for_update().run(as_dict=True)
		)
		if not last_log or last_log[0].log_type != "IN":
			frappe.throw(_("No open check-in found. Please check in before checking out."))

		cutoff = get_checkout_cutoff(last_log[0])
		if get_datetime(self.time) > cutoff:
			frappe.throw(
				title=_("Check-out Window Expired"),
				msg=_(
					"Checking out for a previous day is not allowed. "
					"Please raise an Attendance Request to regularize your attendance."
				),
			)
		validate_checkout_open(last_log[0], self.time)

	def after_insert(self):
		self.queue_realtime_attendance()
		from custom_hr.hrm.doctype.overtime_request.overtime_request import stamp_checkin_shift

		stamp_checkin_shift(self)

	def on_trash(self):
		if hasattr(super(), "on_trash"):
			super().on_trash()
		# Clear read-only references HR cannot edit manually; active (docstatus != 2) Attendances stay linked.
		for field in ("source_checkin", "source_checkout"):
			if frappe.db.has_column("Attendance", field):
				att = frappe.qb.DocType("Attendance")
				col = getattr(att, field)
				frappe.qb.update(att).set(col, None).where((att.docstatus == 2) & (col == self.name)).run()
		if frappe.db.has_column("Employee Checkin", "paired_checkin"):
			ec = frappe.qb.DocType("Employee Checkin")
			frappe.qb.update(ec).set(ec.paired_checkin, None).where(ec.paired_checkin == self.name).run()
		if frappe.db.exists("DocType", "Grooming Check") and frappe.db.has_column("Grooming Check", "checkin"):
			gc = frappe.qb.DocType("Grooming Check")
			frappe.qb.update(gc).set(gc.checkin, None).where(gc.checkin == self.name).run()

	def queue_realtime_attendance(self):
		"""Mark attendance as soon as a check-out completes the day's pair.

		Standard HRMS only finalises attendance after the shift ends via the
		hourly job, so a same-day check-in/out stays invisible to the employee
		calendar and HR until then. Off-shift check-ins (e.g. weekend overtime
		or departments without shifts) are finalized via `offshift_attendance`.
		"""
		if self.log_type != "OUT" or cint(self.skip_auto_attendance):
			return
		# Biometric wall terminals also get scanned mid-day (e.g. door unlock); wait until shift_end
		# before closing Attendance immediately so a later real check-out is not locked out.
		if (
			getattr(self, "flags", None)
			and self.flags.get("from_biometric_device")
			and self.shift_end
			and get_datetime(self.time) < get_datetime(self.shift_end)
		):
			return
		if self.get("attendance_source") == "Outlet":
			if not self.shift:
				return
			frappe.enqueue(
				"custom_hr.services.outlet_attendance.process_outlet_attendance",
				queue="short", enqueue_after_commit=True,
				source_checkin=self.paired_checkin, source_checkout=self.name,
			)
			return
		if not self.shift:
			frappe.enqueue(
				"custom_hr.services.offshift_attendance.process_offshift_attendance",
				queue="short",
				enqueue_after_commit=True,
				employee=self.employee,
				work_date=str(getdate(self.time)),
			)
			return
		frappe.enqueue(
			"custom_hr.overrides.employee_checkin.process_shift_attendance_now",
			queue="short",
			enqueue_after_commit=True,
			shift=self.shift,
			employee=self.employee,
		)


def process_shift_attendance_now(shift: str, employee: str) -> None:
	"""Process auto attendance for one employee's shift without waiting for shift end.

	Called right after a check-out; only runs when the check-in of the pair is
	still unmarked, and processes only that employee's logs without advancing
	the shared `Shift Type.last_sync_of_checkin` or sweeping colleagues for absences.
	"""
	log = frappe.qb.DocType("Employee Checkin")
	native = log.attendance_source.isnull() | (log.attendance_source != "Outlet")
	pending_in = (
		frappe.qb.from_(log).select(log.name).where(
			(log.employee == employee) & (log.shift == shift) & (log.log_type == "IN")
			& (log.attendance.isnull() | (log.attendance == "")) & native
		).limit(1).run()
	)
	if not pending_in:
		return

	# jobs run as the enqueuing user (the employee); attendance marking needs HR rights
	previous_user = frappe.session.user
	frappe.set_user("Administrator")
	try:
		shift_doc = frappe.get_doc("Shift Type", shift)
		if not cint(shift_doc.enable_auto_attendance) or not shift_doc.process_attendance_after:
			return

		last_log = (
			frappe.qb.from_(log).select(log.shift_actual_end).where(
				(log.employee == employee) & (log.shift == shift)
				& (log.attendance.isnull() | (log.attendance == "")) & native
			).orderby(log.shift_actual_end, order=frappe.qb.desc).limit(1).run(as_dict=True)
		)
		cutoff = get_datetime(shift_doc.last_sync_of_checkin) if shift_doc.last_sync_of_checkin else None
		if last_log and last_log[0].shift_actual_end:
			candidate = get_datetime(last_log[0].shift_actual_end) + timedelta(minutes=1)
			cutoff = max(cutoff, candidate) if cutoff else candidate
		if not cutoff:
			return

		logs = shift_doc.get_employee_checkins(employee=employee, sync_cutoff=cutoff)
		if logs:
			shift_doc._process(logs)
	finally:
		frappe.set_user(previous_user)


def get_checkout_cutoff(open_checkin) -> "datetime":
	"""Check-out is allowed until the end of the day the shift (or check-in) belongs to."""
	if open_checkin.get("attendance_source") == "Outlet" and open_checkin.get("checkout_deadline"):
		return get_datetime(open_checkin.get("checkout_deadline"))
	reference_time = open_checkin.get("shift_actual_end") or open_checkin.get("time")
	return get_datetime(reference_time).replace(hour=23, minute=59, second=59, microsecond=0)
