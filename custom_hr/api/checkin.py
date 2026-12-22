# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Self-service context is advisory; the shared lifecycle rechecks on insert."""

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, getdate, now_datetime

from hrms.hr.doctype.shift_assignment.shift_assignment import get_employee_shift

from custom_hr.services.employee_outlet import get_current_employee

from custom_hr.hrm.doctype.outlet import outlet as outlet_configuration
from custom_hr.services.checkout_window import checkout_closed_message, checkout_opens_at
from custom_hr.services.checkin_submission import (
	RESPONSE_FIELDS, checkin_response, request_log_name, submit_self_checkin,
)
from custom_hr.services.department_shift import resolve_department_shift
from custom_hr.services.outlet_checkin import (
	_checkout_snapshot,
	_cutoff,
	_employee_record,
	_has_out,
	_latest_in_for_checkout,
	is_hr_operator,
	validate_new_in_session,
)
from custom_hr.services.outlet_shift import normalize_checkin_datetime, outlet_shift_mode_on, resolve_outlet_shift


@frappe.whitelist(methods=["POST"])
def validate_checkin_location(latitude=None, longitude=None, log_type=None, expected_checkin=None):
	"""Advisory preflight only: no punch, face verification or attendance writes."""
	from hrms.hr.doctype.employee_checkin.employee_checkin import EmployeeCheckin
	from custom_hr.services.business_trip import checkin_business_trip
	from custom_hr.services.outlet_geofence import (
		device_position,
		require_gps,
		validate_department_geofence,
		validate_outlet_geofence,
	)

	context = get_checkin_context()
	if not context["allowed"]:
		frappe.throw(context["message"] or _("Attendance is not available."))
	if log_type != context["next_action"] or (expected_checkin or None) != context["paired_checkin"]:
		frappe.throw(_("Attendance status changed. Close this dialog and try again."))
	if not cint(frappe.db.get_single_value("HR Settings", "allow_geolocation_tracking")):
		return {"valid": True}
	probe = frappe.get_doc({
		"doctype": "Employee Checkin", "employee": context["employee"],
		# Native assignment Date filters normalize datetime values, but not
		# timestamp strings. Keep the same type as a real check-in, otherwise
		# assignments ending today can be skipped and incorrectly pass preflight.
		"time": get_datetime(context["server_time"]), "log_type": log_type,
		"latitude": latitude, "longitude": longitude,
		"attendance_source": context["mode"], "outlet_at_checkin": context["outlet"],
		"shift_work_date": context.get("shift_work_date"),
	})
	if not validate_outlet_geofence(probe) and not validate_department_geofence(probe):
		# Call native methods directly; the override prepares a real session and
		# requires face verification, neither of which belongs in a location probe.
		EmployeeCheckin.fetch_shift(probe)
		if checkin_business_trip(probe):
			lat, lon = device_position(probe)
			require_gps(lat, lon)
			return {"valid": True}
		EmployeeCheckin.validate_distance_from_shift_location(probe)
	return {"valid": True}


@frappe.whitelist(methods=["POST"])
def submit_checkin(log_type: str, latitude=None, longitude=None, request_id: str | None = None, expected_checkin: str | None = None, shift: str | None = None):
	doc, replayed = submit_self_checkin(
		get_current_employee(), log_type,
		latitude=latitude, longitude=longitude, request_id=request_id, expected_checkin=expected_checkin, shift=shift,
	)
	return checkin_response(doc, replayed=replayed)


@frappe.whitelist(methods=["GET"])
def get_checkin_request_result(request_id: str):
	"""Read only one's committed result after an uncertain network response.

	Not found is NOT permission to create a new action: the original request
	may still be running. Clients must retain the UUID until resolved/retried.
	"""
	employee = get_current_employee()
	record = _employee_record(employee, for_update=False)
	if record.user_id != frappe.session.user or record.status != "Active":
		frappe.throw(_("Akun harus terhubung ke karyawan aktif yang sedang login."), frappe.PermissionError)
	name = request_log_name(employee, request_id)
	if not name:
		frappe.throw(_("request_id wajib diisi untuk memeriksa hasil permintaan."))
	row = frappe.db.get_value(
		"Employee Checkin", name, list(RESPONSE_FIELDS), as_dict=True,
	)
	if row and row.employee != employee:
		frappe.throw(_("Hasil permintaan bukan milik karyawan ini."), frappe.PermissionError)
	return checkin_response(row, replayed=True) if row else None


def _shift_choices(candidates):
	"""Same-start shifts for the app's dropdown."""
	return [
		{
			"shift": candidate["shift"],
			"start_time": get_datetime(candidate["shift_start"]).strftime("%H:%M:%S"),
			"end_time": get_datetime(candidate["shift_end"]).strftime("%H:%M:%S"),
		}
		for candidate in candidates
	]


@frappe.whitelist()
def get_checkin_context():
	employee = get_current_employee()
	record = _employee_record(employee, for_update=False)
	if record.user_id != frappe.session.user or record.status != "Active":
		frappe.throw(_("Akun harus terhubung ke karyawan aktif yang sedang login."), frappe.PermissionError)
	now = normalize_checkin_datetime(now_datetime())
	context = {
		"employee": employee, "server_time": str(now), "outlet": record.outlet,
		"mode": "Native", "next_action": "IN", "allowed": True, "reason": None,
		"message": "", "candidate_shift": None, "shift_choices": [], "shift_work_date": str(now.date()),
		"checkout_deadline": None, "checkout_opens_at": None, "paired_checkin": None,
		"incomplete_session": None,
	}

	def block(reason, message, action=None):
		context.update(allowed=False, reason=reason, message=message)
		if action:
			context["next_action"] = action
		return context

	def use_session(row):
		context.update(
			mode="Outlet" if row.attendance_source == "Outlet" else "Native",
			outlet=row.outlet_at_checkin or record.outlet, candidate_shift=row.shift,
			paired_checkin=row.name,
			shift_work_date=str(getdate(row.shift_work_date or row.shift_start or row.time)),
			checkout_deadline=str(_cutoff(row)),
		)

	try:
		latest = _latest_in_for_checkout(employee, for_update=False)
		if latest and latest.attendance_source == "Outlet":
			_checkout_snapshot(latest)
		if latest and get_datetime(latest.time) > now:
			return block("future_in", _("Riwayat IN berada setelah waktu server. Hubungi HR."))
		is_open = bool(latest and not _has_out(latest, for_update=False))
		if is_open and now > _cutoff(latest):
			context["incomplete_session"] = {
				"checkin": latest.name, "in_time": str(latest.time), "shift": latest.shift,
				"outlet": latest.outlet_at_checkin or record.outlet,
				"shift_work_date": str(getdate(latest.shift_work_date or latest.shift_start or latest.time)),
				"checkout_deadline": str(_cutoff(latest)),
				"reason": "missing_checkout",
				"message": _("Sesi melewati batas OUT tanpa check-out. Jam OUT tetap kosong; hubungi HR melalui Attendance Request atau koreksi Attendance yang sesuai."),
			}
		if is_open and get_datetime(latest.time) <= now <= _cutoff(latest):
			use_session(latest)
			context["next_action"] = "OUT"
			opens = checkout_opens_at(latest)
			if opens:
				context["checkout_opens_at"] = str(opens)
				# the server refuses an earlier self-service OUT; HR is exempt there, so here too
				if now < opens and not is_hr_operator():
					return block("checkout_not_open", checkout_closed_message(opens))
			return context
		configured = outlet_shift_mode_on(record.outlet)
		resolution = resolve_outlet_shift(employee, now) if configured else {
			"mode": "Native", "mode_applies": False, "matched": False,
		}
		context["mode"] = resolution["mode"]
		if resolution["mode"] == "Unavailable":
			return block(resolution["code"], resolution["message"])
		if resolution["mode_applies"] and resolution["matched"]:
			values = resolution["checkin_values"]
			context.update(
				candidate_shift=values["shift"], shift_work_date=values["shift_work_date"],
				checkout_deadline=values["checkout_deadline"],
			)
		# Daily/open-session validation takes precedence over displaying an IN
		# outside its window. Expired IN remains empty; no synthetic OUT here.
		probe = frappe._dict(employee=employee, time=now, shift_work_date=context["shift_work_date"])
		try:
			validate_new_in_session(probe, for_update=False)
		except frappe.ValidationError as exc:
			frappe.clear_messages()
			if latest:
				use_session(latest)
			return block("session_complete_or_expired", str(exc), "DONE")
		if not resolution["mode_applies"]:
			department = resolve_department_shift(employee, now)
			if department["applies"] and not get_employee_shift(employee, now, False):  # an explicit Shift Assignment wins
				context["mode"] = "Department"
				if department["matched"]:
					context["candidate_shift"] = department["checkin_values"]["shift"]
				elif department["code"] == "shift_choice_required":
					context.update(shift_choices=_shift_choices(department["candidates"]), message=department["message"])
				elif not department["unscheduled_day"]:
					return block(department["code"], department["message"])
				return context
			# Native employees: show the shift in force (or next up) from Shift Assignment / default shift
			native_shift = get_employee_shift(employee, now, True, "forward")
			if native_shift and not context["candidate_shift"]:
				context["candidate_shift"] = native_shift.shift_type.name
			return context
		if not outlet_configuration.OUTLET_AUTO_SHIFT_READY:
			return block("integration_not_ready", _("Mode shift otomatis belum dapat digunakan sampai integrasi attendance dan scheduler selesai."))
		if resolution["code"] == "shift_choice_required":
			# Not a refusal: the app shows a dropdown and sends the chosen shift with the check-in
			context.update(shift_choices=_shift_choices(resolution["candidates"]), message=resolution["message"])
			return context
		if not resolution["matched"]:
			return block(resolution["code"], resolution["message"])
		return context
	except frappe.ValidationError as exc:
		frappe.clear_messages()
		return block("invalid_session", str(exc))
