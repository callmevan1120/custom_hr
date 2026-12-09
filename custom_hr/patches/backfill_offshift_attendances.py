"""Backfill Attendance for existing unlinked off-shift IN+OUT Employee Checkins."""

from custom_hr.services.offshift_attendance import recover_offshift_attendances


def execute():
	recover_offshift_attendances()
