# Copyright (c) 2026, callmevan1120 and contributors
# For license information, please see license.txt

"""Extend native Frappe HR Travel Request for business trip attendance & geofence rules."""

import frappe
from frappe import _
from frappe.utils import date_diff, formatdate, getdate
from hrms.hr.doctype.travel_request.travel_request import TravelRequest


class CustomTravelRequest(TravelRequest):
	# Cancelling/deleting unlinks read-only references without cascade-cancelling Attendance.
	ignore_linked_doctypes = ("Attendance", "Employee Checkin")

	def validate(self):
		if not self.travel_type:
			self.travel_type = "Domestic"
		super().validate()
		self._validate_dates()
		self._validate_participants()
		self._validate_no_overlap()

	def on_cancel(self):
		if hasattr(super(), "on_cancel"):
			super().on_cancel()
		self._unlink_references()

	def on_trash(self):
		if hasattr(super(), "on_trash"):
			super().on_trash()
		self._unlink_references()

	def _unlink_references(self):
		for doctype in ("Attendance", "Employee Checkin"):
			if not frappe.db.has_column(doctype, "travel_request"):
				continue
			table = frappe.qb.DocType(doctype)
			frappe.qb.update(table).set(table.travel_request, None).where(
				table.travel_request == self.name
			).run()

	def _participant_ids(self) -> list[str]:
		ids = [self.employee] if self.employee else []
		for row in self.get("additional_employees") or []:
			if row.employee and row.employee not in ids:
				ids.append(row.employee)
		return ids

	def _validate_dates(self):
		if not self.get("from_date") or not self.get("to_date"):
			frappe.throw(_("Tanggal Mulai dan Tanggal Selesai wajib diisi."))
		start = getdate(self.from_date)
		end = getdate(self.to_date)
		if end < start:
			frappe.throw(_("Tanggal Selesai tidak boleh sebelum Tanggal Mulai."))
		self.total_days = date_diff(end, start) + 1

	def _validate_participants(self):
		extras = self.get("additional_employees") or []
		if not extras:
			return
		seen = {self.employee} if self.employee else set()
		extra_ids = []
		for row in extras:
			if not row.employee:
				frappe.throw(_("Semua baris Karyawan Tambahan wajib diisi."))
			if row.employee in seen:
				frappe.throw(
					_("Karyawan {0} tercatat lebih dari satu kali pada Travel Request ini.").format(row.employee)
				)
			seen.add(row.employee)
			extra_ids.append(row.employee)

		records = {
			emp.name: emp
			for emp in frappe.get_all(
				"Employee",
				filters={"name": ["in", extra_ids]},
				fields=["name", "employee_name", "status", "company", "department", "outlet", "designation"],
			)
		}
		for row in extras:
			emp = records.get(row.employee)
			if not emp:
				frappe.throw(_("Karyawan {0} tidak ditemukan.").format(row.employee))
			if emp.status != "Active":
				frappe.throw(_("Karyawan {0} ({1}) tidak berstatus Active.").format(emp.employee_name, emp.name))
			if self.company and emp.company != self.company:
				frappe.throw(
					_("Karyawan {0} ({1}) berada di Company {2}, bukan {3}.").format(
						emp.employee_name, emp.name, emp.company, self.company
					)
				)
			row.employee_name = emp.employee_name
			row.department = emp.department
			row.outlet = emp.outlet
			row.designation = emp.designation

	def _validate_no_overlap(self):
		participant_ids = self._participant_ids()
		if not participant_ids:
			return
		if not (
			frappe.db.has_column("Travel Request", "from_date")
			and frappe.db.has_column("Travel Request", "to_date")
		):
			return

		start = getdate(self.from_date)
		end = getdate(self.to_date)
		params = {
			"name": self.name or "",
			"employees": tuple(participant_ids),
			"start": start,
			"end": end,
		}
		conflicts = frappe.db.sql(
			"""
			SELECT tr.name, tr.from_date, tr.to_date, tr.employee, tr.employee_name
			FROM `tabTravel Request` tr
			WHERE tr.docstatus = 1
				AND tr.name != %(name)s
				AND tr.employee IN %(employees)s
				AND tr.from_date <= %(end)s
				AND tr.to_date >= %(start)s
			UNION ALL
			SELECT tr.name, tr.from_date, tr.to_date, pde.employee, pde.employee_name
			FROM `tabTravel Request` tr
			INNER JOIN `tabPerjalanan Dinas Employee` pde
				ON pde.parent = tr.name AND pde.parenttype = 'Travel Request'
			WHERE tr.docstatus = 1
				AND tr.name != %(name)s
				AND pde.employee IN %(employees)s
				AND tr.from_date <= %(end)s
				AND tr.to_date >= %(start)s
			ORDER BY from_date ASC
			LIMIT 1
			""",
			params,
			as_dict=True,
		)
		if conflicts:
			c = conflicts[0]
			frappe.throw(
				_("Karyawan {0} ({1}) sudah memiliki Travel Request {2} pada rentang {3} s.d. {4}.").format(
					c.employee_name or c.employee,
					c.employee,
					c.name,
					formatdate(c.from_date),
					formatdate(c.to_date),
				)
			)
